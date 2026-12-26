#!/usr/bin/env python3
"""Family A2A Bus — agents send/receive messages"""
import json, os, secrets, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from threading import RLock

MSG_FILE = "/opt/data/profiles/sakthai/cache/a2a_messages.json"
TASKS_FILE = "/opt/data/profiles/sakthai/cache/a2a_tasks.json"
MAX_BODY_BYTES = 1_048_576
MAX_STORED_TASKS = 500
RATE_LIMIT_MAX_REQUESTS = 60
RATE_LIMIT_WINDOW_SECONDS = 60.0
ENV_PREFIX = 'A2A_BUS_TOKEN_'
lock = RLock()
_rate_limit_buckets = {}


def _check_rate_limit(caller):
    """Return True if caller is within the sliding-window rate limit."""
    now = time.monotonic()
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    with lock:
        timestamps = [ts for ts in _rate_limit_buckets.get(caller, []) if ts > cutoff]
        if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
            _rate_limit_buckets[caller] = timestamps
            return False
        timestamps.append(now)
        _rate_limit_buckets[caller] = timestamps
        return True


def _task_visible_to(task, caller):
    """Return True if caller created the task, targets is empty, or caller is a target."""
    targets = task.get('targets')
    return caller == task.get('from') or not targets or caller in targets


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
        capped = tasks[-MAX_STORED_TASKS:] if MAX_STORED_TASKS > 0 else []
        with open(TASKS_FILE, 'w') as f:
            json.dump(capped, f, indent=2)

class A2AHandler(BaseHTTPRequestHandler):
    timeout = 15  # an idle connection must not hold its thread

    def _caller(self):
        """Return the agent whose token was sent, or None.

        Each agent has its own A2A_BUS_TOKEN_<AGENT>, so the token is the
        identity; names in the request body are ignored. A token set for two
        agents identifies neither.
        """
        # Requiring JSON makes a browser preflight cross-site requests, which fail.
        if self.headers.get_content_type() != 'application/json':
            return None
        sent = self.headers.get('Authorization', '').encode()
        matches = [
            name[len(ENV_PREFIX):].lower()
            for name, token in os.environ.items()
            if name.startswith(ENV_PREFIX) and token
            and secrets.compare_digest(sent, f'Bearer {token}'.encode())
        ]
        return matches[0] if len(matches) == 1 else None

    def do_POST(self):
        caller = self._caller()
        if caller is None:
            self.send_json({'status': 'error', 'message': 'unauthorized'}, 401)
            return
        if not _check_rate_limit(caller):
            self.send_json({'status': 'error', 'message': 'rate limit exceeded'}, 429)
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
                'from': caller,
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
            msgs = load_msgs()
            inbox = [m for m in msgs if m['to'] in {caller, 'all'}]
            self.send_json({'messages': inbox[-20:]})
            
        elif self.path == '/status':
            msgs = load_msgs()
            agents = set(m['from'] for m in msgs)
            self.send_json({'agents': list(agents), 'total_msgs': len(msgs)})

        elif self.path == '/task/create':
            task = {
                'from': caller,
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
            tasks = [t for t in load_tasks() if _task_visible_to(t, caller)]
            self.send_json({'tasks': tasks, 'count': len(tasks)})
            return

        elif self.path == '/task/status':
            task_id = str(body.get('task_id', '')).strip()
            tasks = load_tasks()
            task = next((t for t in tasks if t['task_id'] == task_id), None)
            if not task:
                self.send_json({'status': 'not_found', 'task_id': task_id})
            elif not _task_visible_to(task, caller):
                self.send_json({'status': 'error', 'message': 'not authorized to view task'}, 403)
            else:
                self.send_json({'status': 'ok', 'task': task})

        elif self.path == '/task/claim':
            task_id = str(body.get('task_id', '')).strip()
            shard_id = body.get('shard_id', '')
            status_code = 200
            with lock:
                tasks = load_tasks()
                task = next((t for t in tasks if t['task_id'] == task_id), None)
                if not task:
                    resp = {'status': 'error', 'message': f'task {task_id} not found'}
                elif task.get('targets') and caller not in task['targets']:
                    resp = {'status': 'error', 'message': 'caller is not in task targets'}
                    status_code = 403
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
                        elif shard.get('status') == 'completed':
                            resp = {'status': 'error', 'message': 'shard already completed'}
                        else:
                            # Claim the shard
                            shard['status'] = 'claimed'
                            shard['claimed_by'] = caller
                            shard['claimed_at'] = time.time()
                            save_tasks(tasks)
                            resp = {'status': 'ok', 'task_id': task_id, 'shard_id': shard_id, 'input': dict(shard)}
            self.send_json(resp, status_code)

        elif self.path == '/task/complete':
            task_id = str(body.get('task_id', '')).strip()
            shard_id = body.get('shard_id', '')
            result = body.get('result', '')
            with lock:
                tasks = load_tasks()
                task = next((t for t in tasks if t['task_id'] == task_id), None)
                if not task:
                    resp = {'status': 'error', 'message': f'task {task_id} not found'}
                else:
                    # Find and update the shard
                    found = denied = False
                    for i, s in enumerate(task.get('shards', [])):
                        sid = s.get('shard_id', s.get('id', i)) if isinstance(s, dict) else i
                        if str(sid) == str(shard_id) or sid == shard_id:
                            if not isinstance(s, dict):
                                s = {'input': s}
                                task['shards'][i] = s
                            found = True
                            if s.get('status') != 'claimed' or s.get('claimed_by') != caller:
                                denied = True
                                break
                            s['status'] = 'completed'
                            s['result'] = result
                            s['completed_at'] = time.time()
                            s['completed_by'] = caller
                            break
                    if not found:
                        resp = {'status': 'error', 'message': f'shard {shard_id} not found in task {task_id}'}
                    elif denied:
                        resp = {'status': 'error', 'message': 'shard is not claimed by you'}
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
    # Every request needs the caller's own token, set here as
    # A2A_BUS_TOKEN_<AGENT>; without one set, all are refused.
    # Loopback by default (bandit B104): the token crosses plain HTTP, so a wider bind exposes it to the network. That mirrors the rule the package's own web
    # server already applies (see `_is_loopback_host` in sakthai/web/server.py):
    # loopback needs no opt-in, anything wider does.
    #
    # Set A2A_BUS_HOST=0.0.0.0 to restore the previous behaviour where the
    # fleet genuinely needs cross-host access.
    host = os.environ.get('A2A_BUS_HOST', '127.0.0.1')
    print(f'Family A2A Bus on {host}:{port}')
    ThreadingHTTPServer((host, port), A2AHandler).serve_forever()
