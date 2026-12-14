"""Crash-safe progress, shared by the sequential service workers."""
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import json
import os
import sqlite3
import time


class Paused(RuntimeError):
    pass


class Journal:
    def __init__(self, directory, manifest, budget, resume=False, extend=False):
        self.directory = Path(directory)
        self.path = self.directory / "progress.sqlite3"
        if resume and not self.path.is_file():
            raise ValueError("No existing run there")
        if not resume:
            self.directory.mkdir(parents=True, exist_ok=False)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not resume:
                db.execute("CREATE TABLE run (settings TEXT, budget INTEGER, next_request REAL)")
                db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, task INTEGER, num INTEGER, event TEXT, data TEXT)")
                db.execute("CREATE UNIQUE INDEX finished ON events(task,num) WHERE event='result'")
                db.execute("INSERT INTO run VALUES(?,?,0)", (json.dumps(manifest,sort_keys=True),budget))
            settings, limit = db.execute("SELECT settings,budget FROM run").fetchone()
            if json.loads(settings) != manifest:
                raise ValueError("Mode, datasets, provider, model or rate differ from this checkpoint")
            if budget != limit:
                if not (extend and budget > limit):
                    raise ValueError("Budget changed. A larger cumulative cap requires --extend-budget")
                db.execute("UPDATE run SET budget=?", (budget,))
                self.insert(db, 0, 0, "extension", previous=limit, budget=budget)
        self.interval = max(60 / manifest["rpm"], 4.1 if manifest["provider"] == "gemini" else 0)
        self.directory = self.directory.resolve()

    def connect(self):
        return sqlite3.connect(self.path, timeout=60)

    @staticmethod
    def insert(db, task, num, event, **data):
        record = dict(task=task, case=num, event=event, timestamp=time.time(), **data)
        return db.execute("INSERT INTO events(task,num,event,data) VALUES(?,?,?,?)",
                          (task,num,event,json.dumps(record))).lastrowid

    def save(self, task, num, event, **data):
        with closing(self.connect()) as db, db:
            return self.insert(db,task,num,event,**data)

    def finished(self):
        with closing(self.connect()) as db:
            return set(db.execute("SELECT task,num FROM events WHERE event='result'"))

    def usage(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT (SELECT count(*) FROM events WHERE event='attempt'),budget FROM run").fetchone()

    def reserve(self, task, num):
        # Commit BEFORE the physical send. Interrupted or ambiguous sends still count.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            budget, ready = db.execute("SELECT budget,next_request FROM run").fetchone()
            used = db.execute("SELECT count(*) FROM events WHERE event='attempt'").fetchone()[0]
            if used >= budget:
                raise Paused("Request budget exhausted")
            wait = ready - time.time()
            if wait > 0:
                time.sleep(wait)
            db.execute("UPDATE run SET next_request=?", (time.time()+self.interval,))
            return self.insert(db,task,num,"attempt",number=used+1)

    def cooldown(self, delay):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE run SET next_request=max(next_request,?)", (time.time()+delay,))

    def export(self):
        # SQLite is authoritative, so a crash halfway through an export loses no progress.
        output = self.directory / "events.jsonl"
        tmp = output.with_suffix(f".{os.getpid()}.tmp")
        with closing(self.connect()) as db, tmp.open("x",encoding="utf8") as f:
            for record, in db.execute("SELECT data FROM events ORDER BY id"):
                f.write(record+"\n")
        os.replace(tmp,output)

    def results(self):
        with closing(self.connect()) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT data FROM events WHERE event='result' ORDER BY task,num")]


class RequestGate:
    HOSTS = {"gemini":"generativelanguage.googleapis.com","claude":"api.anthropic.com"}

    def __init__(self, journal, provider, live, local_port=None):
        self.journal, self.provider, self.live = journal, provider, live
        self.local_port = local_port
        self.task = self.num = 0
        self.pause = None

    def install(self, stack):
        # Anthropic 2.x uses httpx2 while Google GenAI and older Anthropic use httpx.
        import httpx
        transports = {httpx.HTTPTransport}
        try:
            import httpx2
            transports.add(httpx2.HTTPTransport)
        except ModuleNotFoundError:
            pass
        for cls in transports:
            def dispatch(transport, request, original=cls.handle_request):
                return self.intercept(original,transport,request)
            stack.enter_context(patch.object(cls,"handle_request",dispatch))
        self.transports = transports

    def verify(self, provider):
        if self.provider == "claude":
            client = provider.client._client
        else:
            client = provider.client._api_client._httpx_client
        if type(client._transport) not in self.transports:
            raise Paused("Unsupported provider transport")

    def intercept(self, send, transport, request):
        url = request.url
        if (self.local_port and url.host == "127.0.0.1" and url.port == self.local_port
                and url.path == "/query" and json.loads(request.content).get("retrieve_only") is True):
            return send(transport,request)
        if self.pause:
            raise Paused(self.pause)
        if (not self.live or url.scheme != "https" or url.host != self.HOSTS[self.provider]
                or not self.num):
            self.pause = "Unexpected outbound request blocked"
            raise Paused(self.pause)
        try:
            ticket = self.journal.reserve(self.task,self.num)
        except Paused as exc:
            self.pause = str(exc)
            raise
        try:
            response = send(transport,request)
        except Exception as exc:
            self.journal.save(self.task,self.num,"transport_error",ticket=ticket,error=type(exc).__name__)
            self.pause = "Transport failure"
            raise
        status = response.status_code
        retry = response.headers.get("retry-after","")
        delay = int(retry) if retry.isdecimal() and len(retry)<8 else None
        self.journal.save(self.task,self.num,"http",ticket=ticket,status=status,retry_after=delay)
        if status == 429:
            self.journal.cooldown(max(60,delay or 0))
        if status in (401,403,429) or status >= 500:
            self.pause = f"Provider HTTP {status}"
        return response
