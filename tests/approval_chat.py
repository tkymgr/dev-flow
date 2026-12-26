"""Exercise the actual app-server policy layer with a loopback Responses fixture."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import threading


def check_chat(native, cwd, env, command, prompt):
    turns = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            tools = {tool.get("name") for tool in body.get("tools", [])}
            if not turns:
                assert prompt in json.dumps(body["input"], ensure_ascii=False)
                if "shell_command" in tools:
                    name, args = "shell_command", dict(command=command, timeout_ms=90000)
                elif "exec_command" in tools or not tools:
                    name, args = "exec_command", dict(cmd=command, yield_time_ms=90000)
                else:
                    raise AssertionError(str(tools))
                item = dict(type="function_call", name=name, arguments=json.dumps(args), call_id="run1")
            else:
                item = dict(type="message", role="assistant", id="msg_1",
                            content=[dict(type="output_text", text="Finished.")])
            turns.append(item["type"])
            rid = "response_" + str(len(turns))
            events = [{"type": "response.created", "response": {"id": rid}},
                      {"type": "response.output_item.done", "item": item},
                      {"type": "response.completed", "response": {"id": rid, "status": "completed", "output": []}}]
            data = "".join("data: " + json.dumps(e) + "\n\n" for e in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/v1"
        cmd = [str(native), "app-server", "-c", 'model_provider="fixture"', "-c",
               'model_providers.fixture={name="Fixture",base_url="' + url + '",wire_api="responses"}']
        if os.name == "nt":
            cmd.extend(["-c", 'windows.sandbox="unelevated"'])
        proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                encoding="utf-8", text=True)
        timer = threading.Timer(150, proc.kill)
        timer.start()
        commands = []

        def send(**message):
            print(json.dumps(message), file=proc.stdin, flush=True)

        try:
            send(id=1, method="initialize", params=dict(clientInfo=dict(name="approval_test", version="1")))
            for line in proc.stdout:
                obj = json.loads(line)
                if "id" in obj and "method" in obj:
                    raise AssertionError("Unexpected server request: " + obj["method"])
                if "error" in obj:
                    raise AssertionError(str(obj["error"])[:400])
                if obj.get("id") == 1:
                    send(method="initialized")
                    send(id=2, method="thread/start", params=dict(cwd=str(cwd), sandbox="workspace-write",
                         approvalPolicy="on-request", approvalsReviewer="user", ephemeral=True))
                elif obj.get("id") == 2:
                    r = obj["result"]
                    print("Parent permissions:", r["sandbox"], r["approvalPolicy"], r["approvalsReviewer"])
                    assert r["sandbox"]["type"] == "workspaceWrite" and r["approvalPolicy"] == "on-request"
                    assert r["approvalsReviewer"] == "user"
                    send(id=3, method="turn/start", params=dict(threadId=r["thread"]["id"],
                         input=[dict(type="text", text=prompt, text_elements=[])]))
                elif obj.get("method") == "item/completed":
                    item = obj["params"]["item"]
                    if item["type"] == "commandExecution":
                        print("Command:", item["command"], "result:", item["status"], item.get("exitCode"))
                        if item.get("exitCode") != 0:
                            print((item.get("aggregatedOutput") or "")[-900:])
                        commands.append(item.get("exitCode"))
                elif obj.get("method") == "turn/completed":
                    assert obj["params"]["turn"]["status"] == "completed", obj["params"]["turn"].get("error")
                    break
            else:
                raise AssertionError("App-server ended without completing the test turn")
            assert commands == [0] and turns == ["function_call", "message"], (commands, turns)
            print("workspace-write, on-request, user approval requests: 0")
        finally:
            timer.cancel()
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()
