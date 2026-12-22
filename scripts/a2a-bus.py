#!/usr/bin/env python3
"""Family A2A Bus — agents send/receive messages"""
import json, os, secrets, time
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import RLock

MSG_FILE = "/opt/data/profiles/sakthai/cache/a2a_messages.json"
TASKS_FILE = "/opt/data/profiles/sakthai/cache/a2a_tasks.json"
MAX_BODY_BYTES = 1_048_576
lock = RLock()

def load_msgs():
    with lock:
        if os.path.exists(MSG_FILE):
            with open(MSG_FILE) as f:
                return json.load(f)
        return []

def save_msgs(msgs):
    with lock:
        with open(MSG_FILE, 'w') as f:
            json.dump(msgs[-100:], f)  # keep last 100

def load_tasks():
    with lock:
        if os.path.exists(TASKS_FILE):
            with open(TASKS_FILE) as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return list(data.values())
                return data
        return []

def save_tasks(tasks):
    with lock:
        with open(TASKS_FILE, 'w') as f:
            json.dump(tasks, f, indent=2)

class A2AHandler(BaseHTTPRequestHandler):
    def _authorized(self):
        # Requiring JSON makes a browser preflight cross-site requests, which fail.
        token = os.environ.get('A2A_BUS_TOKEN', '')
        sent = self.headers.get('Authorization', '')
        return bool(token) and self.headers.get_content_type() == 'application/json' and (
            secrets.compare_digest(sent.encode(), f'Bearer {token}'.encode())
        )

    def do_POST(self):
        if not self._authorized():
            self.send_json({'status': 'error', 'message': 'unauthorized'}, 401)
            return
        try:
            length = int(self.headers.get('Content-Length', 0))
        except ValueError:
            self.send_json({'status': 'error', 'message': 'invalid Content-Length'}, 400)
            return
        if length < 0:
            self.send_json({'status': 'error', 'message': 'invalid Content-Length'}, 400)
            return
        if length > MAX_BODY_BYTES:
            self.send_json({'status': 'error', 'message': 'request body too large'}, 413)
            return
        try:
            body = json.loads(self.rfile.read(length)) if length > 0 else {}
        except (json.JSONDecodeError, ValueError) as e:
            self.send_json({'status': 'error', 'message': f'invalid JSON: {e}'}, 400)
            return
        except Exception as e:
            self.send_json({'status': 'error', 'message': str(e)}, 400)
            return
        
        if self.path == '/send':
            msg = {
                'from': body.get('from', 'unknown'),
                'to': body.get('to', 'all'),
                'type': body.get('type', 'message'),
                'content': body.get('content', ''),
                'timestamp': time.time()
            }
            with lock:
                msgs = load_msgs()
                msgs.append(msg)
                save_msgs(msgs)
                msg_id = len(msgs) - 1
            self.send_json({'status': 'ok', 'id': msg_id})
            
        elif self.path == '/inbox':
            agent = body.get('agent', '')
            msgs = load_msgs()
            inbox = [m for m in msgs if m['to'] in {agent, 'all'}]
            self.send_json({'messages': inbox[-20:]})
            
        elif self.path == '/status':
            msgs = load_msgs()
            agents = set(m['from'] for m in msgs)
            self.send_json({'agents': list(agents), 'total_msgs': len(msgs)})

        elif self.path == '/task/create':
            task = {
                'from': body.get('from', 'unknown'),
                'task_id': str(body.get('task_id', '')).strip() or f"task_{int(time.time())}",
                'description': body.get('description', ''),
                'targets': body.get('targets', []),
                'shards': body.get('shards', []),
                'status': 'queued',
                'created': time.time(),
                'updated': time.time(),
            }
            with lock:
                tasks = load_tasks()
                existing = [t for t in tasks if t['task_id'] == task['task_id']]
                if existing:
                    if existing[0].get('from') != task['from']:
                        conflict = True
                    else:
                        existing[0].update(task)
                        save_tasks(tasks)
                        conflict = False
                else:
                    tasks.append(task)
                    save_tasks(tasks)
                    conflict = False
            if conflict:
                self.send_json(
                    {'status': 'error', 'message': 'cannot overwrite task owned by another agent'},
                    403,
                )
                return
            self.send_json({'status': 'ok', 'task_id': task['task_id'], 'shards': len(task['shards'])})
            return

        elif self.path == '/task/list':
            tasks = load_tasks()
            self.send_json({'tasks': tasks, 'count': len(tasks)})
            return

        elif self.path == '/task/status':
            task_id = str(body.get('task_id', '')).strip()
            tasks = load_tasks()
            task = next((t for t in tasks if t['task_id'] == task_id), None)
            if not task:
                self.send_json({'status': 'not_found', 'task_id': task_id})
            else:
                self.send_json({'status': 'ok', 'task': task})

        elif self.path == '/task/claim':
            task_id = str(body.get('task_id', '')).strip()
            shard_id = body.get('shard_id', '')
            agent = body.get('agent', 'unknown')
            with lock:
                tasks = load_tasks()
                task = next((t for t in tasks if t['task_id'] == task_id), None)
                if not task:
                    resp = {'status': 'error', 'message': f'task {task_id} not found'}
                else:
                    # Find the shard and try to claim it
                    shard = None
                    shard_idx = -1
                    for i, s in enumerate(task.get('shards', [])):
                        # Handle both list and dict shard formats
                        sid = s.get('shard_id', s.get('id', i)) if isinstance(s, dict) else i
                        if str(sid) == str(shard_id) or sid == shard_id:
                            shard = s
                            shard_idx = i
                            break
                    if shard is None and isinstance(shard_id, int):
                        # Try numeric index
                        if 0 <= shard_id < len(task.get('shards', [])):
                            shard = task['shards'][shard_id]
                            shard_idx = shard_id

                    if shard is None:
                        resp = {'status': 'error', 'message': f'shard {shard_id} not found in task {task_id}'}
                    else:
                        # Normalize shard to dict early so .get / item assignment works
                        if not isinstance(shard, dict):
                            shard = {'input': shard}
                            task['shards'][shard_idx] = shard

                        if shard.get('status') == 'claimed':
                            resp = {'status': 'error', 'message': 'shard already claimed by another agent'}
                        else:
                            # Claim the shard
                            shard['status'] = 'claimed'
                            shard['claimed_by'] = agent
                            shard['claimed_at'] = time.time()
                            save_tasks(tasks)
                            resp = {'status': 'ok', 'task_id': task_id, 'shard_id': shard_id, 'input': dict(shard)}
            self.send_json(resp)

        elif self.path == '/task/complete':
            task_id = str(body.get('task_id', '')).strip()
            shard_id = body.get('shard_id', '')
            agent = body.get('from', 'unknown')
            result = body.get('result', '')
            with lock:
                tasks = load_tasks()
                task = next((t for t in tasks if t['task_id'] == task_id), None)
                if not task:
                    resp = {'status': 'error', 'message': f'task {task_id} not found'}
                else:
                    # Find and update the shard
                    found = False
                    for i, s in enumerate(task.get('shards', [])):
                        sid = s.get('shard_id', s.get('id', i)) if isinstance(s, dict) else i
                        if str(sid) == str(shard_id) or sid == shard_id:
                            if not isinstance(s, dict):
                                s = {'input': s}
                                task['shards'][i] = s
                            s['status'] = 'completed'
                            s['result'] = result
                            s['completed_at'] = time.time()
                            s['completed_by'] = agent
                            found = True
                            break
                    if not found:
                        resp = {'status': 'error', 'message': f'shard {shard_id} not found in task {task_id}'}
                    else:
                        # Check if all shards are done
                        all_done = all((isinstance(s, dict) and s.get('status') == 'completed') for s in task.get('shards', []))
                        task['status'] = 'completed' if all_done else 'in_progress'
                        task['updated'] = time.time()
                        save_tasks(tasks)
                        resp = {'status': 'ok', 'task_id': task_id, 'shard_id': shard_id, 'all_done': all_done}
            self.send_json(resp)

        else:
            self.send_json({'status': 'error', 'message': 'unknown endpoint'})
    
    def send_json(self, d, status=200):
        self.send_response(status)
        self.send_header('Content-type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(d).encode())

if __name__ == '__main__':
    port = int(os.environ.get('A2A_BUS_PORT', '3005'))
    # Every request needs the bearer token in A2A_BUS_TOKEN; without one set, all
    # are refused. Loopback by default (bandit B104): the token crosses plain
    # HTTP, so a wider bind exposes it to the network. That mirrors the rule the package's own web
    # server already applies (see `_is_loopback_host` in sakthai/web/server.py):
    # loopback needs no opt-in, anything wider does.
    #
    # Set A2A_BUS_HOST=0.0.0.0 to restore the previous behaviour where the
    # fleet genuinely needs cross-host access.
    host = os.environ.get('A2A_BUS_HOST', '127.0.0.1')
    print(f'Family A2A Bus on {host}:{port}')
    HTTPServer((host, port), A2AHandler).serve_forever()
