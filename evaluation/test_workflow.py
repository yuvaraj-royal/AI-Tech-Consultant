import json
from contextlib import ExitStack
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from workflow_cases import follow_up, import_quality, HIGH_RISK
from workflow_state import Journal, Paused, RequestGate
from run import dataset


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"test"
        self.settings = dict(provider="gemini",rpm=14,digests=["abc"])
        self.enterContext(patch("workflow_state.time.sleep"))

    def test_resume_keeps_spent_tickets_and_completed_cases(self):
        j = Journal(self.path,self.settings,2)
        j.reserve(1,1)
        j.save(1,1,"result",passed=False)
        j.reserve(1,2)  # process interrupted before response
        j.save(1,2,"interrupted",reason="timeout")
        resumed = Journal(self.path,self.settings,2,resume=True)
        self.assertEqual(resumed.finished(),{(1,1)})
        self.assertEqual(resumed.usage(),(2,2))
        with self.assertRaises(Paused):
            resumed.reserve(1,2)
        with self.assertRaises(ValueError):
            Journal(self.path,self.settings,3,resume=True)
        with self.assertRaises(ValueError):
            Journal(self.path,self.settings | {"digests":["other"]},2,resume=True)
        extended = Journal(self.path,self.settings,3,resume=True,extend=True)
        extended.reserve(1,2)
        self.assertEqual(extended.usage(),(3,3))
        extended.export()
        events = [json.loads(line)["event"] for line in (self.path/"events.jsonl").read_text().splitlines()]
        self.assertEqual(events.count("attempt"),3)
        self.assertIn("extension",events)

    def test_rate_limit_persists_across_workers(self):
        j = Journal(self.path,self.settings,3)
        with patch("workflow_state.time.time",return_value=1024),patch("workflow_state.time.sleep") as sleep:
            j.reserve(1,1)
            other = Journal(self.path,self.settings,3,resume=True)
            other.reserve(2,1)
            self.assertAlmostEqual(sleep.call_args.args[0],60/14)
            j.cooldown(120)
            other.reserve(2,2)
            self.assertAlmostEqual(sleep.call_args.args[0],120)

    def test_gate_reserves_before_transport_and_honors_retry_after(self):
        j = Journal(self.path,self.settings,2)
        gate = RequestGate(j,"gemini",True)
        gate.num = gate.task = 1
        req = httpx.Request("POST","https://generativelanguage.googleapis.com/generate")
        def send(_,request):
            self.assertEqual(j.usage(),(1,2))
            return httpx.Response(429,headers={"retry-after":"90"})
        with patch.object(j,"cooldown") as delay:
            gate.intercept(send,None,req)
            delay.assert_called_once_with(90)
        with self.assertRaises(Paused):
            gate.intercept(send,None,req)
        self.assertEqual(j.usage(),(1,2))

    def test_disallowed_or_offline_transports_never_dispatch(self):
        j = Journal(self.path,self.settings,0)
        for live,host in [(False,"generativelanguage.googleapis.com"),(True,"unknown.invalid"),
                          (True,"generativelanguage.googleapis.com")]:
            gate = RequestGate(j,"gemini",live)
            gate.task = gate.num = 1
            with self.assertRaises(Paused):
                gate.intercept(self.fail,None,httpx.Request("POST","https://"+host))
        self.assertEqual(j.usage(),(0,0))

    def test_actual_sdk_transports_observe_the_cap_without_a_network_connection(self):
        from google import genai
        from anthropic import Anthropic
        self.enterContext(patch.dict(os.environ,{"GOOGLE_API_KEY":"","GOOGLE_GEMINI_BASE_URL":""}))
        for name in ("gemini","claude"):
            journal = Journal(self.path/name,self.settings | {"provider":name},1)
            gate = RequestGate(journal,name,True)
            gate.task = gate.num = 1
            sent = []
            def local_response(_,request):
                sent.append(request.url.host)
                if name=="gemini":
                    payload = {"candidates":[{"content":{"role":"model","parts":[{"text":"OK"}]}}]}
                else:
                    payload = {"id":"msg_test","type":"message","role":"assistant","model":"mock",
                               "content":[{"type":"text","text":"OK"}],"stop_reason":"end_turn",
                               "usage":{"input_tokens":1,"output_tokens":1}}
                library = __import__(type(request).__module__.split(".")[0])
                return library.Response(200,json=payload)
            with ExitStack() as stack:
                stack.enter_context(patch("socket.socket.connect",side_effect=AssertionError("network disabled")))
                stack.enter_context(patch.object(httpx.HTTPTransport,"handle_request",local_response))
                try:
                    import httpx2
                    stack.enter_context(patch.object(httpx2.HTTPTransport,"handle_request",local_response))
                except ModuleNotFoundError:
                    pass
                gate.install(stack)
                if name == "gemini":
                    client = genai.Client(api_key="offline",vertexai=False,http_options={
                        "retry_options":{"attempts":1}})
                    def ask():
                        return client.models.generate_content(model="gemini-3.5-flash-lite",contents="Test").text
                else:
                    client = Anthropic(api_key="offline",base_url="https://api.anthropic.com",max_retries=0)
                    def ask():
                        return client.messages.create(model="mock",max_tokens=8,
                            messages=[{"role":"user","content":"Test"}]).content[0].text
                try:
                    gate.verify(SimpleNamespace(client=client))
                    self.assertEqual(ask(),"OK")
                    with self.assertRaises(Exception):
                        ask()
                    self.assertEqual(sent,[gate.HOSTS[name]])
                    self.assertEqual(gate.pause,"Request budget exhausted")
                finally:
                    client.close()

    def test_dataset_plan_and_followup(self):
        self.assertEqual([len(dataset(i)) for i in (1,2,3)],[25,30,25])
        self.assertEqual(sum(r["category"] not in HIGH_RISK for r in dataset(2)),25)
        self.assertEqual(sum(r["action"]=="requirement" for r in dataset(3)),20)
        for row in dataset(3):
            self.assertNotEqual(follow_up(row)[1],row["feature"])
        self.assertFalse(all(import_quality("Open Import Members via CSV File.").values()))
