"""Run the application workflows. Offline by default. No service DB is used for writes."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock, patch

from run import HERE, MODELS, TASKS, dataset, meter
from workflow_cases import HIGH_RISK, prepare_offline, knowledge, inbox, scope, import_quality
from workflow_state import Journal, Paused, RequestGate


def python_for(task):
    return HERE.parent / TASKS[task-1] / ".venv" / ("Scripts/python.exe" if os.name=="nt" else "bin/python")


def serve_index():
    """Local retrieval-only Task 1 instance for downstream workers. Stop when parent exits."""
    import socket
    import threading
    import uvicorn
    sys.path.insert(0, str(Path.cwd()))
    from api import create_app
    with tempfile.TemporaryDirectory() as temp, socket.socket() as sock:
        os.environ.update(LLM_PROVIDER="retrieval_only", KNOWLEDGE_BRAIN_INGESTION_UTC="",
                          KNOWLEDGE_BRAIN_STATE_DB=str(Path(temp)/"state.db"))
        app = create_app()
        from fastapi import Request, Response
        @app.middleware("http")
        async def isolate(request: Request, call_next):
            if request.url.path != "/query" or request.method != "POST":
                return Response(status_code=404)
            return await call_next(request)
        sock.bind(("127.0.0.1",0))
        server = uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        def watch():
            while not server.started:
                time.sleep(.05)
            print("READY",sock.getsockname()[1] if app.state.store is not None else 0,flush=True)
            sys.stdin.readline()
            server.should_exit = True
        threading.Thread(target=watch,daemon=True).start()
        server.run(sockets=[sock])


@contextmanager
def retrieval_service():
    with subprocess.Popen([str(python_for(1)),str(Path(__file__).resolve()),"--serve-index"],
                          cwd=HERE.parent/TASKS[0],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
        try:
            for line in proc.stdout:
                if line.startswith("READY "):
                    port = int(line.split()[1])
                    if port:
                        yield port
                        return
                    break
            raise RuntimeError("Local index unavailable")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.terminate()


def run_case(task, num, row, client, adapter, sdk, upstream, gate, journal, settings):
    from workflow_cases import HIGH_RISK
    gate.task, gate.num = task, num
    if sdk is not None:
        prepare_offline(task,num,row,sdk,upstream)
    checks, calls, result = {}, [], {}
    started = time.perf_counter()
    def post(route, data=None, expected=200):
        r = client.post(route,json=data) if data is not None else client.post(route)
        journal.save(task,num,"route",route=route,status=r.status_code,calls=calls)
        if gate.pause:
            raise Paused(gate.pause)
        if r.status_code != expected:
            if r.status_code in (401,403,429) or r.status_code >= 500:
                raise Paused(f"Application HTTP {r.status_code}")
            raise ValueError(f"Unexpected HTTP {r.status_code}")
        return r.json()
    error = None
    with ExitStack() as stack:
        if gate.live:
            meter(stack,settings["provider"],adapter,calls)
        try:
            if task==1:
                knowledge(row,post,checks,result)
            elif task==2:
                inbox(row,client,post,checks,result)
                if row["category"] in HIGH_RISK:
                    checks["no_generation"] = not calls if gate.live else not upstream.called
            else:
                scope(row,client,post,checks,result)
            if task in (1,2) and row["answer"]:
                if not gate.live:
                    checks["fixture"] = result["fixture_match"]
                elif row["question"]=="How can I import members?":
                    result["stages"] = import_quality(result["answer"])
                    checks["complete_import"] = all(result["stages"].values())
        except Paused as exc:
            gate.pause = str(exc)
        except Exception as exc:
            checks["completed"] = False
            error = type(exc).__name__
        if gate.pause:
            journal.save(task,num,"interrupted",reason=gate.pause,calls=calls,checks=checks,
                         ms=round((time.perf_counter()-started)*1000,1),**result)
            raise Paused(gate.pause)
    elapsed = round((time.perf_counter()-started)*1000,1)
    passed = bool(checks) and all(checks.values())
    journal.save(task,num,"result",model=settings["model"],provider=settings["provider"],
                 mode=settings["mode"],dataset=settings["digests"][task-1],ms=elapsed,
                 checks=checks,passed=passed,calls=calls,error=error,**result)
    print(f"Task {task} case {num} {'PASS' if passed else 'FAIL'} {elapsed} ms",flush=True)


def worker(task, opts, journal, settings):
    sys.path.insert(0,str(Path.cwd()))
    import httpx
    from api import create_app
    from fastapi.testclient import TestClient
    from dotenv import dotenv_values
    name = settings["provider"]
    live = settings["mode"] != "offline"
    key_name = "GEMINI_API_KEY" if name=="gemini" else "ANTHROPIC_API_KEY"
    key = (os.getenv(key_name) or dotenv_values(".env").get(key_name) or "").strip() if live else "offline"
    if not key:
        raise Paused(f"Missing {key_name}")
    gate = RequestGate(journal,name,live,opts.local_port)
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        os.environ.update({key_name:key, "LLM_PROVIDER":name, MODELS[name][0]:settings["model"],
            "INBOX_AUTO_SIMULATE":"0","INBOX_SEED_SYNTHETIC":"0","SCOPE_HOURLY_RATE":"100",
            "SCOPE_CURRENCY":"USD","SCOPE_PRODUCTIVE_HOURS_PER_DAY":"6",
            "KNOWLEDGE_BRAIN_STATE_DB":str(temp/"kb.db"),"KNOWLEDGE_BRAIN_INGESTION_UTC":"",
            "TASK1_URL":f"http://127.0.0.1:{opts.local_port or 8000}"})
        gate.install(stack)
        sdk, upstream = None, None
        if not live:
            sdk = stack.enter_context(patch("google.genai.Client" if name=="gemini"
                                            else "anthropic.Anthropic")).return_value
            upstream = Mock()
            upstream.collection.count.return_value = 2
        if task==1:
            app = create_app() if live else create_app(lambda:upstream)
        else:
            app = create_app(db_path=temp/"state.db",
                             transport=None if live else httpx.MockTransport(upstream))
        client = stack.enter_context(TestClient(app))
        if client.get("/health").status_code != 200:
            raise Paused("Application health check failed")
        adapter = (app.state.generator if task==1 else app.state.provider if task==2
                   else app.state.analyst.provider)
        if not adapter or adapter.model != settings["model"]:
            raise Paused("Provider unavailable or wrong model")
        if live:
            gate.verify(adapter)
        done = journal.finished()
        for num,row in enumerate(dataset(task),1):
            if (task,num) in done or (settings["mode"]=="sample" and num>1):
                continue
            run_case(task,num,row,client,adapter,sdk,upstream,gate,journal,settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live-sample",action="store_true",help="case 1 per task")
    mode.add_argument("--live-full",action="store_true",help="all 80 cases; requires --budget")
    parser.add_argument("--provider",choices=list(MODELS),default="gemini")
    parser.add_argument("--budget",type=int,help="cumulative physical request cap")
    parser.add_argument("--rpm",type=int,default=14)
    directory = parser.add_mutually_exclusive_group()
    directory.add_argument("--output",type=Path,help="new run directory")
    directory.add_argument("--resume",type=Path,help="existing run directory")
    parser.add_argument("--extend-budget",action="store_true")
    parser.add_argument("--worker",type=int,choices=(1,2,3),help=argparse.SUPPRESS)
    parser.add_argument("--local-port",type=int,help=argparse.SUPPRESS)
    parser.add_argument("--serve-index",action="store_true",help=argparse.SUPPRESS)
    opts = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE="1",ANONYMIZED_TELEMETRY="False")
    if opts.serve_index:
        serve_index()
        return 0
    label = "full" if opts.live_full else "sample" if opts.live_sample else "offline"
    if opts.live_full and not opts.budget:
        parser.error("Full live runs require an explicit positive --budget")
    if not 1 <= opts.rpm <= 15:
        parser.error("--rpm must be 1 through 15")
    budget = opts.budget if opts.budget is not None else (5 if opts.live_sample else 0)
    if budget < 0 or (label=="offline" and budget) or (opts.live_sample and budget>5):
        parser.error("Offline budget must be 0; samples allow up to 5 requests")
    if opts.extend_budget and not opts.resume:
        parser.error("--extend-budget requires --resume")
    variable, default = MODELS[opts.provider]
    model = (os.getenv(variable) or default) if label!="offline" else "scripted-"+opts.provider
    rows = [dataset(t) for t in range(1,4)]
    if list(map(len,rows)) != [25,30,25]:
        parser.error("Expected 25, 30 and 25 cases")
    digests = [hashlib.sha256(json.dumps(r,sort_keys=True).encode()).hexdigest() for r in rows]
    settings = dict(mode=label,model=model,provider=opts.provider,rpm=opts.rpm,digests=digests,version=1)
    path = (opts.resume or opts.output or HERE/f"workflow-{label}-{time.time_ns()}").resolve()
    try:
        journal = Journal(path,settings,budget,bool(opts.resume),opts.extend_budget)
    except (ValueError,FileExistsError) as exc:
        parser.error(str(exc))
    if opts.worker:
        try:
            worker(opts.worker,opts,journal,settings)
        except Paused as exc:
            print(f"Paused: {exc}",flush=True)
            return 2
        return 0
    print(label,opts.provider,model,path,flush=True)
    target = 3 if label=="sample" else 80
    code = 0
    try:
        with ExitStack() as stack:
            port = None
            for t,folder in enumerate(TASKS,1):
                count = 1 if label=="sample" else len(rows[t-1])
                if all((t,i) in journal.finished() for i in range(1,count+1)):
                    continue
                if t>1 and label!="offline" and not port:
                    port = stack.enter_context(retrieval_service())
                cmd = [str(python_for(t)),str(Path(__file__).resolve()),"--worker",str(t),
                       "--resume",str(path),"--budget",str(budget),"--rpm",str(opts.rpm),
                       "--provider",opts.provider]
                if label!="offline":
                    cmd.append("--live-"+label)
                if port:
                    cmd.extend(["--local-port",str(port)])
                code = subprocess.run(cmd,cwd=HERE.parent/folder).returncode
                if code:
                    break
    finally:
        journal.export()
        results = journal.results()
        print(f"{len(results)}/{target} complete, {sum(r['passed'] for r in results)} passed; "
              f"physical API attempts {journal.usage()[0]}/{budget}")
    if code or len(results)!=target:
        return 2
    return int(any(not r["passed"] for r in results))


if __name__ == "__main__":
    sys.exit(main())
