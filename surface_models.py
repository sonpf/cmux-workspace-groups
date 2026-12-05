"""Per-terminal model labels for the cmux custom sidebar `workspace-agents` (2026-11-23 형).

The sidebar data has no model field, so:
- note(raw): called from the Claude and agy status lines; stores the raw model name for this cmux terminal
  ($CMUX_SURFACE_ID) in state/surface-models/<surface>. Writes only when the name changed (one writer per terminal).
- tick(): called from the 20 s job (cmux-agent-restore.py). Reads those files plus Codex's per-terminal
  ~/.codex/cmux-surface-<surface>.config.toml (newer matching entry wins), turns names into short labels (ops5.5·md,
  sol6.2·xh, nen4·hi), and writes them into each workspace's description as `models: AA8F4CEC|main-agent=ops5.5·md ; ...`. A description that
  does not start with `models:` belongs to the user and is never touched. When a live Codex tab is provably stuck
  `working` in cmux's chat session registry despite verified `Idle` + rollout turn completion (`task_complete` /
  `turn_aborted`) and no conflict/human-wait, appends a turn-timestamp-bound ` ; idle: <SURFACE_UUID>/<REF>|<SID>@<SINCE>,<LAST_ACT>,<IDLE_AT>`
  token (contains no `=`, so legacy parsers ignore it) for `workspace-groups` to display as `idle` without touching
  native cmux sessions or Stop hooks. agy and Claude tabs left `working` after an Esc cancel (no Stop hook, 2026-11-28
  형) get the same token with a 4th field naming the agent (`,antigravity` / `,claude`), which only that agent's row
  accepts: agy after agy_esc_idle.py's two-tick screen check, Claude after its own session file says idle. No model calls; one `cmux tree --json` per tick, and set-description only for
  workspaces whose text changed.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import socket
import stat
import subprocess
import time
from pathlib import Path

HOME = Path.home()
DIR = Path(__file__).resolve().parent / 'state' / 'surface-models'
CODEX_GLOB = 'cmux-surface-*.config.toml'
PREFIX = 'models:'
KEEP = 7 * 86400
PRUNE_EVERY = 3600  # s: scan surface-models/ for 7-day TTL expiry at most once per hour
SOCKET_RPC_TIMEOUT = 2.0
SOCKET_RPC_MAX_BYTES = 4 * 1024 * 1024
CMUX = '/Applications/cmux.app/Contents/Resources/bin/cmux'
CMUX_SOCKET = HOME / '.local' / 'state' / 'cmux' / 'cmux.sock'
CODEX_HOOK_SESSIONS = HOME / '.cmuxterm' / 'codex-hook-sessions.json'
CODEX_SIDEBAR_DIR = HOME / '.codex' / 'lifecycle-state' / 'sidebar'
CODEX_TERMINALS_DIR = HOME / '.codex' / 'lifecycle-state' / 'terminals'
CLAUDE_SESSIONS_DIR = HOME / '.claude' / 'sessions'
CLAUDE_SESSION_LIMIT = 256 * 1024
CLAUDE_HOOK_SESSIONS = HOME / '.cmuxterm' / 'claude-hook-sessions.json'
CLAUDE_HOOK_LIMIT = 4 * 1024 * 1024
AGY_HOOK_SESSIONS = HOME / '.cmuxterm' / 'antigravity-hook-sessions.json'
AGY_HOOK_LIMIT = 8 * 1024 * 1024
CLAUDE_LATE_IDLE_EVENTS = frozenset(('Stop', 'Notification', 'SessionStart'))
CLAUDE_WEEKLY_LIMIT_BODY = re.compile(
    r"You've hit your (?:weekly )?limit · resets (?:[1-9]|1[0-2])(?::[0-5][0-9])?(?:am|pm) \([A-Za-z][A-Za-z0-9_+/-]*\)"
)
CLAUDE_LIMIT_PROMPT_RE = re.compile(r'(?m)^[ \t]*❯[ \t\u00a0]*$')
CLAUDE_LIMIT_BANNER_RE = re.compile(r'(?m)^[ \t]*(?:⚠|⏺)\s+Usage limit reached\s+·')
CLAUDE_WAIT_STALE = 12 * 3600  # sidebar-fix.py WAIT_STALE: a background-work mark counts this long
CLAUDE_PROMPT_STALE = 20       # sidebar-fix.py PROMPT_STALE
IDLE_OVERRIDE_MIN_AGE = 40  # aligned with agy_esc_idle (~35-40s two-tick confirm; preserves 30s safety guards)
STOP_HOOK_CLOCK_SLACK = 2.0
ROLLOUT_TAIL_BYTES = 262144
SURFACE_RE = re.compile(r'^[0-9A-Fa-f-]{36}$')
WORKING_SINCE_RE = re.compile(
    r'^working\(since:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}\s+[0-9]{2}:[0-9]{2}:[0-9]{2}\s+[+-][0-9]{4})\)'
)
ROLLOUT_END_EVENTS = frozenset(('task_complete', 'turn_aborted'))
ROLLOUT_ACTIVE_EVENTS = frozenset((
    'task_started',
    'user_message',
    'exec_command_begin',
    'patch_apply_begin',
    'mcp_tool_call_begin',
    'agent_reasoning',
    'agent_message',
))
ROLLOUT_ACTIVE_RESPONSE_ITEMS = frozenset(('function_call', 'custom_tool_call', 'web_search_call'))
FAMILIES = ('opus', 'sonnet', 'haiku', 'fable', 'sol', 'astra', 'luna', 'neon', 'carbon', 'argon', 'hydrogen', 'flash', 'orchestrator')
# 2026-11-23 형: 모델은 소문자 3글자 + 버전, effort는 2글자 (메모 model-effort-abbreviations)
ABBR = {'opus': 'ops', 'sonnet': 'snt', 'haiku': 'hku', 'fable': 'fab', 'astra': 'ast', 'sol': 'sol', 'luna': 'lun',
        'neon': 'nen', 'argon': 'arg', 'carbon': 'crb', 'hydrogen': 'hyd', 'flash': 'fls', 'orchestrator': 'orc'}
EFFORT = {'minimal': 'mn', 'low': 'lo', 'medium': 'md', 'high': 'hi', 'xhigh': 'xh', 'max': 'mx'}


def _safe_read_regular(path, *, limit=256 * 1024):
    """Read a regular non-symlink file owned by the current uid within limit, returning (st, bytes) or (None, None)."""
    fd = None
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > limit:
            return None, None
        chunks, total = [], 0
        while total <= limit:
            part = os.read(fd, min(65536, limit + 1 - total))
            if not part:
                break
            chunks.append(part)
            total += len(part)
        if total > limit:
            return None, None
        return st, b''.join(chunks)
    except OSError:
        return None, None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def note(raw, effort='', agent=''):
    """Record the model and effort, with an optional third field for the writing agent."""
    try:
        sid = os.environ.get('CMUX_SURFACE_ID', '')
        raw = str(raw or '').strip()[:80]
        if not SURFACE_RE.match(sid) or not raw or raw in ('?', 'agy', 'Codex'):
            return
        eff = str(effort or '').strip().lower()[:20]
        if any(ch in raw + eff for ch in '\t\r\n'):
            return
        if agent in ('claude', 'antigravity'):
            raw = '\t'.join((raw, eff, agent))
        elif eff:
            raw = raw + '\t' + eff
        path = DIR / sid.upper()
        _, prev_raw = _safe_read_regular(path, limit=4096)
        if prev_raw is not None and prev_raw.decode('utf-8', 'replace') == raw:
            return
        DIR.mkdir(parents=True, exist_ok=True)
        import tempfile
        fd, tmp = tempfile.mkstemp(prefix='.tmp-', dir=str(DIR))
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(raw.encode('utf-8'))
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception:
        pass


def _family(name):
    return next((family for family in FAMILIES if re.search(
        r'(?<![a-z])' + family + r'(?![a-z])', name.lower())), None)


def _status_model_agent(raw):
    name, _, rest = raw.partition('\t')
    _, sep, source = rest.partition('\t')
    if sep:
        return source.strip()
    family = _family(name)
    if family in ('opus', 'sonnet', 'haiku', 'fable'):
        return 'claude'
    if family in ('astra', 'sol'):
        return 'codex'
    if family:
        return 'antigravity'
    return None


def label(raw):
    """'Claude Opus 5.5<TAB>medium' -> ops5.5·md, 'gpt-6.2-sol<TAB>xhigh' -> sol6.2·xh, 'Gemini 4 Neon' -> nen4."""
    name, _, rest = (raw or '').partition('\t')
    eff, _, _ = rest.partition('\t')
    s = name.lower()
    fam = _family(s)
    ver = re.search(r'(\d+(?:\.\d+)?)', s)
    if not fam:
        return ''
    eff = eff.strip().lower()
    return ABBR[fam] + (ver.group(1) if ver else '') + ('·' + EFFORT.get(eff, eff[:2]) if eff else '')


def _read_model_file(path, now):
    """Return (mtime_ns, mtime, raw) or None for one regular non-symlink surface-models file, unlinking if expired."""
    st, raw = _safe_read_regular(path, limit=4096)
    if st is None or raw is None:
        return None
    if now - st.st_mtime > KEEP:
        try:
            os.unlink(str(path))
        except OSError:
            pass
        return None
    return (st.st_mtime_ns, st.st_mtime, raw.decode('utf-8', 'replace'))


def _read_codex_toml(path):
    """Return (mtime_ns, mtime, raw) or None for one regular non-symlink Codex config.toml. Never deletes files."""
    st, raw = _safe_read_regular(path, limit=256 * 1024)
    if st is None or raw is None:
        return None
    txt = raw.decode('utf-8', 'replace')
    m = re.search(r'^model\s*=\s*"([^"]+)"', txt, re.M)
    e = re.search(r'^model_reasoning_effort\s*=\s*"([^"]+)"', txt, re.M)
    if not m:
        return None
    return (st.st_mtime_ns, st.st_mtime, m.group(1) + ('\t' + e.group(1) if e else ''))


def _maybe_prune_dir(now):
    """Periodically unlink expired 7-day regular surface-models/* files without following symlinks or blocking on FIFOs."""
    if not DIR.is_dir():
        return
    stamp = DIR / '.last-prune'
    rfd = None
    try:
        rfd = os.open(str(stamp), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        st = os.fstat(rfd)
        if not stat.S_ISREG(st.st_mode):
            return
        if 0 <= now - st.st_mtime < PRUNE_EVERY:
            return
    except FileNotFoundError:
        pass
    except OSError:
        return  # symlink (ELOOP) or unreadable: refuse without following or overwriting
    finally:
        if rfd is not None:
            try:
                os.close(rfd)
            except OSError:
                pass
    try:
        with os.scandir(DIR) as it:
            for de in it:
                if not SURFACE_RE.match(de.name):
                    continue
                try:
                    st = de.stat(follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode) and now - st.st_mtime > KEEP:
                        os.unlink(de.path)
                except OSError:
                    pass
    except OSError:
        return
    wfd = None
    try:
        wfd = os.open(str(stamp), os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        if stat.S_ISREG(os.fstat(wfd).st_mode):
            os.ftruncate(wfd, 0)
            os.write(wfd, str(int(now)).encode('utf-8'))
            try:
                os.utime(wfd, (now, now))
            except (OSError, TypeError):
                pass
    except OSError:
        pass
    finally:
        if wfd is not None:
            try:
                os.close(wfd)
            except OSError:
                pass


def _known(active_sids=None, now=None, providers=None):
    """surface -> (mtime, raw) from status-line notes and Codex per-terminal configs.
    When active_sids is provided, inspects directory names via scandir and opens only files matching
    active surfaces (case-insensitively across mixed/case-sensitive volumes), picking the newest mtime_ns."""
    now = time.time() if now is None else now
    wanted = None
    if active_sids is not None:
        wanted = {s.upper() for s in active_sids if isinstance(s, str) and SURFACE_RE.match(s)}
        if not wanted:
            _maybe_prune_dir(now)
            return {}

    providers = providers or {}
    best = {}  # SID_UPPER -> (mtime_ns, mtime, raw)
    if DIR.is_dir():
        try:
            with os.scandir(DIR) as it:
                for de in it:
                    if not SURFACE_RE.match(de.name):
                        continue
                    sid_up = de.name.upper()
                    if wanted is not None and sid_up not in wanted:
                        continue
                    entry = _read_model_file(Path(de.path), now)
                    if entry is None:
                        continue
                    agent = providers.get(sid_up)
                    raw = entry[2]
                    source = _status_model_agent(raw)
                    # Legacy Claude names may be third-party models in agy.
                    # A recorded source always takes precedence over the name.
                    legacy_claude_in_agy = (agent == 'antigravity' and source == 'claude'
                                            and raw.count('\t') < 2)
                    if agent and source != agent and not legacy_claude_in_agy:
                        continue
                    if sid_up not in best or entry[0] > best[sid_up][0]:
                        best[sid_up] = entry
        except OSError:
            pass

    codex_dir = HOME / '.codex'
    if codex_dir.is_dir():
        prefix_len = len('cmux-surface-')
        suffix_len = len('.config.toml')
        try:
            with os.scandir(codex_dir) as it:
                for de in it:
                    low = de.name.lower()
                    if not (low.startswith('cmux-surface-') and low.endswith('.config.toml')):
                        continue
                    sid_raw = de.name[prefix_len:-suffix_len]
                    if not SURFACE_RE.match(sid_raw):
                        continue
                    sid_up = sid_raw.upper()
                    if wanted is not None and sid_up not in wanted:
                        continue
                    if providers.get(sid_up, 'codex') != 'codex':
                        continue
                    entry = _read_codex_toml(Path(de.path))
                    if entry is not None and (sid_up not in best or entry[0] > best[sid_up][0]):
                        best[sid_up] = entry
        except OSError:
            pass

    if wanted is not None:
        _maybe_prune_dir(now)
    return {sid: (mtime, raw) for sid, (_ns, mtime, raw) in best.items()}


def _socket_path():
    uid = os.getuid()
    for cand in (os.environ.get('CMUX_SOCKET_PATH'), str(CMUX_SOCKET)):
        if not cand:
            continue
        try:
            st = os.lstat(cand)
        except OSError:
            continue
        if stat.S_ISSOCK(st.st_mode) and st.st_uid == uid:
            return cand
    return None


def _socket_rpc(method, params=None, timeout=SOCKET_RPC_TIMEOUT, max_bytes=SOCKET_RPC_MAX_BYTES):
    """Read-only JSON-RPC call to cmux Unix socket (~1-2 ms) with total monotonic deadline and byte cap."""
    sock_path = _socket_path()
    if not sock_path:
        return None
    deadline = time.monotonic() + max(0.0, float(timeout))
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            s.settimeout(remaining)
            s.connect(sock_path)
            payload = json.dumps({'id': '1', 'method': method, 'params': params or {}}, ensure_ascii=False) + '\n'
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            s.settimeout(remaining)
            s.sendall(payload.encode('utf-8'))
            chunks = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                s.settimeout(remaining)
                chunk = s.recv(min(65536, max_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    return None
                chunks.append(chunk)
                if b'\n' in chunk:
                    break
        buf = b''.join(chunks)
        if not buf:
            return None
        nl = buf.find(b'\n')
        if nl >= 0:
            buf = buf[:nl]
        resp = json.loads(buf.decode('utf-8', 'replace'))
        if not isinstance(resp, dict) or resp.get('ok') is False or resp.get('error'):
            return None
        result = resp.get('result')
        return result if isinstance(result, dict) else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _read_json(path, limit=4 * 1024 * 1024):
    _, raw = _safe_read_regular(path, limit=limit)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode('utf-8'))
        return data if isinstance(data, dict) else None
    except (ValueError, UnicodeDecodeError, TypeError, RecursionError):
        return None


def _is_working_state(state):
    return isinstance(state, str) and (state == 'working' or state.startswith('working('))


def _is_waiting_state(state):
    return isinstance(state, str) and (state.startswith('needs_input') or state.startswith('waiting'))


def _parse_working_since(state):
    if not isinstance(state, str):
        return 0
    m = WORKING_SINCE_RE.match(state.strip())
    if not m:
        return 0
    try:
        return int(datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S %z').timestamp())
    except ValueError:
        return 0


def _parse_iso_utc(raw):
    if not isinstance(raw, str) or not raw:
        return None
    s = raw.strip()
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_start_seconds(pid):
    try:
        out = subprocess.run(
            ['/bin/ps', '-o', 'lstart=', '-p', str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
            env={'LC_ALL': 'C', 'TZ': 'UTC', 'PATH': '/bin:/usr/bin'},
        ).stdout.strip()
        if not out:
            return None
        dt = datetime.strptime(' '.join(out.split()), '%a %b %d %H:%M:%S %Y').replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _codex_sidebar_entry(ws_upper, surf_upper, cache):
    if ws_upper not in cache:
        h = hashlib.sha256(ws_upper.encode('utf-8')).hexdigest()[:20]
        cache[ws_upper] = _read_json(CODEX_SIDEBAR_DIR / (h + '.json'))
    data = cache[ws_upper]
    surfaces = data.get('surfaces') if isinstance(data, dict) else None
    if not isinstance(surfaces, dict):
        return None
    entry = surfaces.get(surf_upper)
    if isinstance(entry, dict):
        return entry
    for k, v in surfaces.items():
        if isinstance(k, str) and k.upper() == surf_upper and isinstance(v, dict):
            return v
    return None


def _codex_terminal_binding(surf_upper):
    h = hashlib.sha256(surf_upper.encode('utf-8')).hexdigest()[:20]
    data = _read_json(CODEX_TERMINALS_DIR / (h + '.json'))
    if not isinstance(data, dict):
        return None, None
    sid = data.get('session_id')
    pid = data.get('pid')
    if not isinstance(sid, str) or not sid or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None, None
    return sid.lower(), pid


def _rollout_last_terminal_event(transcript_path, restored=False):
    """Read the last terminal event from a bounded tail if no newer prompt or tool activity follows it."""
    fd = None
    try:
        fd = os.open(str(transcript_path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return None
        size = st.st_size
        start = max(0, size - ROLLOUT_TAIL_BYTES)
        os.lseek(fd, start, os.SEEK_SET)
        chunks, total = [], 0
        while total <= ROLLOUT_TAIL_BYTES:
            part = os.read(fd, min(65536, ROLLOUT_TAIL_BYTES + 1 - total))
            if not part:
                break
            chunks.append(part)
            total += len(part)
        raw = b''.join(chunks)
    except OSError:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    if len(raw) > ROLLOUT_TAIL_BYTES or (restored and not raw.endswith(b'\n')):
        return None
    lines = raw.decode('utf-8', 'replace').splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    last_end = None
    last_activity_idx = -1
    for idx, line in enumerate(lines):
        try:
            obj = json.loads(line)
        except ValueError:
            if restored:
                return None
            continue
        if not isinstance(obj, dict):
            continue
        otype = obj.get('type')
        payload = obj.get('payload')
        if not isinstance(payload, dict):
            continue
        ptype = payload.get('type')
        if otype == 'event_msg':
            if ptype in ROLLOUT_END_EVENTS:
                ev_ts = _parse_iso_utc(obj.get('timestamp'))
                turn_id = payload.get('turn_id')
                body = payload.get('last_agent_message')
                last_end = (ptype, turn_id if isinstance(turn_id, str) else '', ev_ts, idx,
                            isinstance(body, str) and bool(body.strip()))
            elif ptype in ROLLOUT_ACTIVE_EVENTS:
                last_activity_idx = idx
        elif otype == 'response_item':
            if ptype in ROLLOUT_ACTIVE_RESPONSE_ITEMS or (ptype == 'message' and payload.get('role') == 'user'):
                last_activity_idx = idx
    return last_end if last_end and last_activity_idx <= last_end[3] else None


def _rollout_reply_turn(transcript_path, expected_turn_id, completion_at):
    end = _rollout_last_terminal_event(transcript_path)
    if not end:
        return None
    ptype, turn, stamp, _, answered = end
    if not (ptype == 'task_complete' and turn and answered and stamp is not None):
        return None
    if not expected_turn_id:
        # Without same-turn ID proof from the hook record, restrict to a tight timestamp match so
        # older replies (e.g. 25 s - 95 s ago) are never promoted to a new unread badge.
        return turn if abs(completion_at - stamp) <= 0.5 else None
    if turn != expected_turn_id:
        return None
    if -10 <= completion_at - stamp <= 30:
        return turn
    if stamp <= completion_at + 10 and completion_at - stamp <= 120:
        try:
            mtime = os.stat(transcript_path).st_mtime
        except OSError:
            mtime = None
        if mtime is not None and abs(mtime - completion_at) <= 15:
            return turn
    return None


def _rollout_turn_completed(transcript_path, expected_turn_id, working_since, observed_at, now, restored=False):
    if not restored and not expected_turn_id and working_since <= 0:
        return False
    end = _rollout_last_terminal_event(transcript_path, restored=restored)
    if not end:
        return False
    _, end_turn_id, ev_ts, _, _ = end
    if expected_turn_id and end_turn_id != expected_turn_id:
        return False
    if ev_ts is None:
        return False
    if working_since > 0 and ev_ts < working_since - 2:
        return False
    if ev_ts > observed_at + 5:
        return False
    if now - ev_ts < IDLE_OVERRIDE_MIN_AGE:
        return False
    return True


def _codex_idle_overrides(now=None, dump=...):
    """Return {SURFACE_UUID_UPPER: {sid, since, last_act, idle_at}} ONLY for verified stuck-working Codex tabs.
    Steady state cost: 1 local socket RPC (chat.sessions.dump); if no live Codex session is working, 0 extra reads.
    Even when Codex is working normally, stops after 1 tiny sidebar JSON read when sidebar status != Idle."""
    now = time.time() if now is None else now
    if dump is ...:
        dump = _socket_rpc('chat.sessions.dump')
    sessions = dump.get('sessions') if isinstance(dump, dict) else None
    if not isinstance(sessions, list):
        return {}

    by_surface = {}
    candidates = []
    for sess in sessions:
        if not isinstance(sess, dict):
            continue
        state = sess.get('state')
        if state == 'ended':
            continue
        surf = sess.get('surface_id')
        if not isinstance(surf, str) or not SURFACE_RE.match(surf):
            continue
        surf_upper = surf.upper()
        by_surface.setdefault(surf_upper, []).append(sess)
        if sess.get('agent') == 'codex' and sess.get('pid_alive') is True and _is_working_state(state):
            candidates.append((surf_upper, sess))

    if not candidates:
        return {}

    sidebar_cache = {}
    hook_by_surface = None
    pid_starts = {}
    overrides = {}

    for surf_upper, sess in candidates:
        ws = sess.get('workspace_id')
        sid = sess.get('session_id')
        pid = sess.get('pid')
        last_act = sess.get('last_activity')
        if (not isinstance(ws, str) or not SURFACE_RE.match(ws)
                or not isinstance(sid, str) or not sid or sid.lower().startswith('fallback-')
                or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0
                or not isinstance(last_act, (int, float)) or isinstance(last_act, bool) or last_act <= 0):
            continue
        ws_upper = ws.upper()
        sid_lower = sid.lower()

        # Cheap local gate: Codex's own footer must already report Idle for this exact PID.
        # Allow a narrow STOP_HOOK_CLOCK_SLACK window here; exact Stop-vs-non-Stop enforcement happens
        # once codex-hook-sessions.json is inspected below.
        sb = _codex_sidebar_entry(ws_upper, surf_upper, sidebar_cache)
        if not isinstance(sb, dict) or sb.get('status') != 'Idle' or sb.get('pid') != pid:
            continue
        observed_at = sb.get('observed_at')
        if (not isinstance(observed_at, (int, float)) or isinstance(observed_at, bool)
                or observed_at + STOP_HOOK_CLOCK_SLACK < last_act
                or now - observed_at < IDLE_OVERRIDE_MIN_AGE
                or now - last_act < IDLE_OVERRIDE_MIN_AGE):
            continue

        # Hold back if any other non-ended session on the same tab is working/waiting or belongs to another live PID.
        conflict = False
        for other in by_surface.get(surf_upper, ()):
            if other is sess:
                continue
            ost = other.get('state')
            if _is_working_state(ost) or _is_waiting_state(ost):
                conflict = True
                break
            if other.get('pid_alive') is True and other.get('pid') != pid:
                conflict = True
                break
        if conflict:
            continue

        # Load cmux's codex hook session records lazily once per tick (only when a stuck suspect exists).
        if hook_by_surface is None:
            hook_by_surface = {}
            hdata = _read_json(CODEX_HOOK_SESSIONS)
            hrecs = hdata.get('sessions') if isinstance(hdata, dict) else None
            if isinstance(hrecs, dict):
                for hsid, hrec in hrecs.items():
                    if not isinstance(hsid, str) or not isinstance(hrec, dict):
                        continue
                    hsf = hrec.get('surfaceId')
                    if isinstance(hsf, str) and SURFACE_RE.match(hsf):
                        hook_by_surface.setdefault(hsf.upper(), []).append((hsid.lower(), hrec))

        rec = None
        hook_conflict = False
        for hsid, hrec in hook_by_surface.get(surf_upper, ()):
            hpid = hrec.get('pid')
            if not _pid_alive(hpid):
                continue
            if hsid == sid_lower and hpid == pid:
                rec = hrec
            else:
                if (hpid != pid
                        or hrec.get('agentLifecycle') in ('running', 'backgroundWorkPending', 'needsInput')
                        or hrec.get('runtimeStatus') in ('needsInput', 'waiting')):
                    hook_conflict = True
                    break
        if hook_conflict or rec is None:
            continue
        if (rec.get('agentLifecycle') in ('backgroundWorkPending', 'needsInput')
                or rec.get('runtimeStatus') in ('needsInput', 'waiting')):
            continue
        upd = rec.get('updatedAt')
        born = rec.get('pidStartSeconds')
        if (not isinstance(upd, (int, float)) or isinstance(upd, bool)
                or not isinstance(born, (int, float)) or isinstance(born, bool)):
            continue
        same_stop = (
            rec.get('agentLifecycle') == 'idle'
            and rec.get('runtimeStatus') == 'idle'
            and rec.get('hookEventName') == 'Stop'
        )
        if same_stop:
            if (observed_at + STOP_HOOK_CLOCK_SLACK < last_act
                    or observed_at + STOP_HOOK_CLOCK_SLACK < upd):
                continue
        else:
            if observed_at <= last_act or upd >= observed_at:
                continue

        # PID liveness, PID generation, and terminal binding verification.
        if not _pid_alive(pid):
            continue
        if pid not in pid_starts:
            pid_starts[pid] = _pid_start_seconds(pid)
        real_start = pid_starts[pid]
        if real_start is None or abs(real_start - born) > 2:
            continue
        b_sid, b_pid = _codex_terminal_binding(surf_upper)
        if b_sid != sid_lower or b_pid != pid:
            continue

        # Live cmux input state check: never override human-wait / typing-blocked / background-pending panes.
        inp = _socket_rpc('surface.input_state', {'surface_id': surf_upper, 'workspace_id': ws_upper})
        if not isinstance(inp, dict):
            continue
        if (inp.get('waiting_on_human') is True
                or inp.get('blocks_typing') is True
                or inp.get('lifecycle') in ('needsInput', 'backgroundWorkPending')
                or inp.get('state') in ('needs_input', 'waiting', 'waiting_on_human')):
            continue
        inp_ws = inp.get('workspace_id')
        if isinstance(inp_ws, str) and inp_ws and inp_ws.upper() != ws_upper:
            continue

        # Final proof from rollout tail: current turn ended with task_complete / turn_aborted and no newer activity.
        tp_hook = rec.get('transcriptPath') if isinstance(rec.get('transcriptPath'), str) else ''
        tp_dump = sess.get('transcript_path') if isinstance(sess.get('transcript_path'), str) else ''
        if tp_hook and tp_dump and os.path.realpath(tp_hook) != os.path.realpath(tp_dump):
            continue
        tp = tp_hook or tp_dump
        if not tp:
            continue
        expected_turn = rec.get('activePromptTurnId') or rec.get('lastPromptTurnId') or ''
        if not isinstance(expected_turn, str):
            expected_turn = ''
        since_int = _parse_working_since(sess.get('state'))
        if not _rollout_turn_completed(tp, expected_turn, since_int, observed_at, now):
            continue

        last_act_int = int(math.ceil(last_act))
        idle_at_int = max(int(math.ceil(observed_at)), last_act_int)
        overrides[surf_upper] = {
            'sid': sid_lower,
            'since': since_int,
            'last_act': last_act_int,
            'idle_at': idle_at_int,
        }

    return overrides


def _agy_idle_overrides(now=None, dump=..., tree=None):
    """{SURFACE_UUID_UPPER: {sid, since, last_act, idle_at, agent: 'antigravity'}} for agy tabs that agy_esc_idle.py
    confirmed as Esc-cancelled (two ticks, quiet stamps, live identity, input state, screen). `tree` is accepted for
    the tick contract and not needed. With no working agy in the dump: no read, no RPC."""
    now = time.time() if now is None else now
    if dump is ...:
        dump = _socket_rpc('chat.sessions.dump')
    import agy_esc_idle
    return agy_esc_idle.update(now=now, dump=dump, rpc=_socket_rpc)


def _claude_session_file(pid):
    """~/.claude/sessions/<pid>.json as a dict: a regular file of ours, not a link or FIFO, at most 256 KiB."""
    path = CLAUDE_SESSIONS_DIR / ('%d.json' % pid)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > CLAUDE_SESSION_LIMIT:
            return None
        raw = os.read(fd, CLAUDE_SESSION_LIMIT + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > CLAUDE_SESSION_LIMIT:
        return None
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _claude_hook_sessions():
    """cmux's ~/.cmuxterm/claude-hook-sessions.json `sessions` as {sid_lower: record}: a regular file of ours, not a
    link or FIFO, at most 4 MiB. Anything else gives {} (callers then fail closed)."""
    try:
        fd = os.open(CLAUDE_HOOK_SESSIONS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > CLAUDE_HOOK_LIMIT:
            return {}
        chunks, total = [], 0
        while total <= CLAUDE_HOOK_LIMIT:
            b = os.read(fd, min(1 << 20, CLAUDE_HOOK_LIMIT + 1 - total))
            if not b:
                break
            chunks.append(b)
            total += len(b)
    except OSError:
        return {}
    finally:
        os.close(fd)
    if total > CLAUDE_HOOK_LIMIT:
        return {}
    try:
        data = json.loads(b''.join(chunks).decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    recs = data.get('sessions') if isinstance(data, dict) else None
    if not isinstance(recs, dict):
        return {}
    return {k.lower(): v for k, v in recs.items() if isinstance(k, str) and isinstance(v, dict)}


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _claude_hook_confirms_idle(hrec, sid_lower, pid, surf_upper, ws_upper, since_int, su, last_act, now):
    """True only when cmux's own Claude hook record proves this turn settled with Stop (so a later cmux
    last_activity is the idle_prompt Notification Claude Code sends 60 s after Stop, not a new turn)."""
    if not isinstance(hrec, dict):
        return False
    hsid = hrec.get('sessionId')
    if hsid is not None and (not isinstance(hsid, str) or hsid.lower() != sid_lower):
        return False
    up = hrec.get('updatedAt')
    if (hrec.get('pid') != pid or isinstance(hrec.get('pid'), bool)
            or str(hrec.get('surfaceId') or '').upper() != surf_upper
            or str(hrec.get('workspaceId') or '').upper() != ws_upper
            or hrec.get('agentLifecycle') != 'idle'
            or hrec.get('turnSettled') is not True
            or hrec.get('hadPendingBackgroundWorkAtStop') is True
            or hrec.get('hookEventName') not in CLAUDE_LATE_IDLE_EVENTS
            or not _num(up) or up < since_int or up > now + 5):
        return False
    return abs(up - su) <= 10 or (su - 5 <= up <= last_act + 5)


def _claude_marks_block(sid, status_at, now, *, prompt_slack=1):
    """True when sidebar-fix's prompt / background-wait mark for this session (state/claude/ or the old root) is
    live, or exists but cannot be read (fail closed)."""
    import common as cm
    for leaf, stale, slack in (('wait-%s.json' % sid, CLAUDE_WAIT_STALE, 1),
                               ('prompt-%s.json' % sid, CLAUDE_PROMPT_STALE, prompt_slack)):
        try:
            paths = (cm.claude_state_path(leaf), os.path.join(cm.STATE, leaf))
        except OSError:
            return True
        for path in paths:
            if not os.path.lexists(path):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                return True
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > 65536:
                    return True
                mark = json.loads(os.read(fd, 65537).decode('utf-8'))
            except (OSError, ValueError, UnicodeDecodeError, RecursionError):
                return True
            finally:
                os.close(fd)
            t = mark.get('t') if isinstance(mark, dict) else None
            if not isinstance(t, (int, float)) or isinstance(t, bool) or not math.isfinite(t):
                return True
            if now - t <= stale or t >= status_at - slack:
                return True
    return False


def _claude_proc_start(raw):
    """procStart ("Thu Nov 26 11:17:36 2026") in epoch seconds, or None. Claude Code stores it as `ps -o lstart=` in the
    C locale and UTC (no zone in the text; all 11 live sessions matched libproc's start second exactly as UTC and were
    32400 s off as KST, 2026-11-28 1st review), so it is read as UTC whatever this process's TZ is."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return datetime.strptime(' '.join(raw.split()), '%a %b %d %H:%M:%S %Y').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _claude_live_start(pid):
    try:
        from tick_context import process_start
        return process_start(pid)
    except Exception:
        return None


# A numbered choice menu at the bottom of a Claude tab (the weekly-limit "What do you want to do?" dialog): a `❯`/`>`
# cursor on any item, then `Enter to confirm` / `Esc to cancel` below it. The auto-resume banner (an empty `❯` prompt
# and no menu) never matches. Shared with sidebar-fix.py (one rule, 2026-12-05 P2-6).
CLAUDE_MENU_FIRST = re.compile(r'(?m)^[ \t\u00a0]*[❯>][ \t\u00a0]*\d+\.[ \t\u00a0]+\S')
CLAUDE_MENU_CONFIRM = re.compile(r'Enter to confirm|Esc to cancel')
NEEDS_TOKEN = 'needs: %s|%s,claude'
_NEEDS_UUID = re.compile(r'\A[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z')


def claude_choice_menu_text(text):
    """True when `text` (a tab's last lines) ends in a numbered choice menu with its confirm line below it."""
    if not isinstance(text, str):
        return False
    first = CLAUDE_MENU_FIRST.search(text)
    return bool(first and CLAUDE_MENU_CONFIRM.search(text, first.end()))


def _claude_choice_waits(dump):
    """{SURFACE_UPPER: sid} of Claude tabs waiting on a real choice menu (2026-12-05 P2-6): the session file of the
    live process says status waiting / waitingFor 'dialog open' with a procStart matching that process (same uid),
    and the tab's last 20 lines show a numbered choice menu. A read that fails, or anything odd: not listed. One
    small session-file read per live Claude row; the screen is read only for a 'dialog open' session."""
    sessions = dump.get('sessions') if isinstance(dump, dict) else None
    out = {}
    for sess in (sessions if isinstance(sessions, list) else ()):
        if not isinstance(sess, dict) or sess.get('agent') != 'claude' or sess.get('pid_alive') is not True:
            continue
        sid, surf, ws, pid = (sess.get(k) for k in ('session_id', 'surface_id', 'workspace_id', 'pid'))
        if (not all(isinstance(v, str) and _NEEDS_UUID.match(v) for v in (sid, surf, ws))
                or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1):
            continue
        rec = _claude_session_file(pid)
        if (not isinstance(rec, dict) or rec.get('pid') != pid or str(rec.get('sessionId') or '').lower() != sid.lower()
                or rec.get('status') != 'waiting' or rec.get('waitingFor') != 'dialog open'):
            continue
        live, recorded = _claude_live_start(pid), _claude_proc_start(rec.get('procStart'))
        if (not isinstance(live, tuple) or len(live) < 3 or live[2] != os.getuid() or recorded is None
                or abs(live[0] - recorded) > 2):
            continue
        try:
            screen = _socket_rpc('surface.read_text', {'surface_id': surf.upper(), 'workspace_id': ws.upper(),
                                                       'lines': 20})
        except Exception:
            continue
        if (isinstance(screen, dict) and str(screen.get('surface_id') or '').upper() == surf.upper()
                and claude_choice_menu_text(screen.get('text'))):
            out[surf.upper()] = sid.lower()
    return out


def _claude_weekly_limit_failure(record):
    return (isinstance(record, dict) and record.get('hookEventName') == 'StopFailure'
            and record.get('agentLifecycle') == 'needsInput' and record.get('runtimeStatus') == 'idle'
            and record.get('turnSettled') is True and record.get('hadPendingBackgroundWorkAtStop') is False
            and isinstance(record.get('lastBody'), str)
            and CLAUDE_WEEKLY_LIMIT_BODY.fullmatch(record['lastBody']) is not None)


def _claude_weekly_limit_idle(session, record, sessions, live, now):
    """A settled weekly limit with an empty terminal prompt is display-only idle when all live evidence agrees."""
    sid, pid = session.get('sessionId'), session.get('pid')
    surface, workspace = record.get('surfaceId'), record.get('workspaceId')
    if (not all(isinstance(v, str) and SURFACE_RE.fullmatch(v) for v in (sid, surface, workspace))
            or record.get('sessionId') != sid or type(pid) is not int or pid <= 1 or record.get('pid') != pid
            or session.get('status') != 'idle' or session.get('waitingFor') not in (None, '')
            or not isinstance(sessions, list)):
        return False
    generation = (record.get('pidStartSeconds'), record.get('pidStartMicroseconds'))
    recorded = _claude_proc_start(session.get('procStart'))
    if (not all(type(v) is int for v in generation) or live != (*generation, os.getuid())
            or recorded is None or recorded != generation[0]):
        return False

    rows = [r for r in sessions if isinstance(r, dict) and r.get('state') != 'ended'
            and str(r.get('surface_id') or '').upper() == surface.upper()]
    if len(rows) != 1:
        return False
    row = rows[0]
    if (row.get('agent') != 'claude' or row.get('pid_alive') is not True or row.get('pid') != pid
            or str(row.get('session_id') or '').lower() != sid.lower()
            or str(row.get('workspace_id') or '').upper() != workspace.upper()):
        return False
    since = _parse_working_since(row.get('state'))
    status_at, session_updated_at = session.get('statusUpdatedAt'), session.get('updatedAt')
    hook_at, last_activity = record.get('updatedAt'), row.get('last_activity')
    if not all(_num(v) for v in (status_at, session_updated_at, hook_at, last_activity)):
        return False
    status_at /= 1000
    # An already-settled failure identifies this turn precisely. Its own older prompt can be within a second
    # of the idle transition, but a prompt at or after that transition and all live background marks still block.
    if (since <= 0 or not since <= status_at <= session_updated_at / 1000 <= hook_at <= now
            or hook_at - status_at > 2 or not since <= last_activity <= hook_at
            or now - hook_at < IDLE_OVERRIDE_MIN_AGE or _claude_marks_block(sid.lower(), status_at, now, prompt_slack=0)):
        return False
    inp = _socket_rpc('surface.input_state', {'surface_id': surface.upper(), 'workspace_id': workspace.upper()})
    if (not isinstance(inp, dict) or inp.get('terminal') is not True
            or str(inp.get('surface_id') or '').upper() != surface.upper()
            or str(inp.get('workspace_id') or '').upper() != workspace.upper()):
        return False
    if (inp.get('lifecycle') == 'idle' and inp.get('state') == 'empty'
            and inp.get('waiting_on_human') is False and inp.get('blocks_typing') is False):
        return True
    # Claude Code's auto-resume limit banner under an empty `❯` prompt makes cmux report
    # lifecycle='needsInput' + state='dialog'; confirm both the banner and empty prompt on screen.
    if not (inp.get('lifecycle') == 'needsInput' and inp.get('state') == 'dialog'
            and inp.get('waiting_on_human') is True):
        return False
    screen = _socket_rpc('surface.read_text', {
        'surface_id': surface.upper(),
        'workspace_id': workspace.upper(),
        'lines': 15,
    })
    if (not isinstance(screen, dict) or not isinstance(screen.get('text'), str)
            or str(screen.get('surface_id') or '').upper() != surface.upper()
            or str(screen.get('workspace_id') or '').upper() != workspace.upper()):
        return False
    tail = screen['text']
    return bool(CLAUDE_LIMIT_PROMPT_RE.search(tail) and CLAUDE_LIMIT_BANNER_RE.search(tail))


def _claude_idle_overrides(now=None, dump=...):
    """{SURFACE_UUID_UPPER: {sid, since, last_act, idle_at, agent: 'claude'}} for Claude tabs cmux keeps working while
    Claude's own session file (~/.claude/sessions/<pid>.json) has said idle for 60 s+ since after the last activity
    (an Esc cancel can skip the Stop hook). Also needed: no prompt / background-wait mark, cmux input state not
    waiting, nothing else on the tab, same PID generation (procStart). Zero reads when no Claude is working."""
    now = time.time() if now is None else now
    if dump is ...:
        dump = _socket_rpc('chat.sessions.dump')
    sessions = dump.get('sessions') if isinstance(dump, dict) else None
    if not isinstance(sessions, list):
        return {}
    by_surface, candidates = {}, []
    for sess in sessions:
        if not isinstance(sess, dict) or sess.get('state') == 'ended':
            continue
        surf = sess.get('surface_id')
        if not isinstance(surf, str) or not SURFACE_RE.match(surf):
            continue
        by_surface.setdefault(surf.upper(), []).append(sess)
        if sess.get('agent') == 'claude' and sess.get('pid_alive') is True and _is_working_state(sess.get('state')):
            candidates.append((surf.upper(), sess))
    overrides, hook_recs = {}, None
    for surf_upper, sess in candidates:
        ws, sid, pid, last_act = (sess.get('workspace_id'), sess.get('session_id'), sess.get('pid'),
                                  sess.get('last_activity'))
        if (not isinstance(ws, str) or not SURFACE_RE.match(ws)
                or not isinstance(sid, str) or not SURFACE_RE.match(sid)
                or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1
                or not isinstance(last_act, (int, float)) or isinstance(last_act, bool)
                or not math.isfinite(last_act) or last_act <= 0):
            continue
        ws_upper, sid_lower = ws.upper(), sid.lower()
        since_int = _parse_working_since(sess.get('state'))
        if since_int <= 0:
            continue
        if any(other is not sess and (_is_working_state(other.get('state')) or _is_waiting_state(other.get('state'))
                                      or (other.get('pid_alive') is True and other.get('pid') != pid))
               for other in by_surface.get(surf_upper, ())):
            continue
        rec = _claude_session_file(pid)
        if (not isinstance(rec, dict) or rec.get('pid') != pid or not isinstance(rec.get('sessionId'), str)
                or rec['sessionId'].lower() != sid_lower or rec.get('status') != 'idle'):
            continue
        su = rec.get('statusUpdatedAt')
        if not isinstance(su, (int, float)) or isinstance(su, bool) or not math.isfinite(su):
            continue
        su = su / 1000.0
        if su < since_int or now - su < IDLE_OVERRIDE_MIN_AGE or su > now + 5:
            continue
        late_idle = False
        if su <= last_act:
            # Claude Code sends Notification(idle_prompt) 60 s after Stop; cmux then moves last_activity past the
            # session file's statusUpdatedAt (2026-11-30: a tab stuck `working` 13 h+). Accept that only when the
            # last activity is itself 60 s+ old and cmux's hook record proves the turn settled with Stop.
            if now - last_act < IDLE_OVERRIDE_MIN_AGE or last_act > now + 5:
                continue
            if hook_recs is None:
                hook_recs = _claude_hook_sessions()
            hrec = hook_recs.get(sid_lower)
            late_idle = _claude_hook_confirms_idle(hrec, sid_lower, pid, surf_upper, ws_upper,
                                                   since_int, su, last_act, now)
            if not late_idle and (not _claude_weekly_limit_failure(hrec)
                                  or not _claude_weekly_limit_idle(rec, hrec, by_surface[surf_upper],
                                                                  _claude_live_start(pid), now)):
                continue
        if su > last_act or late_idle:
            if not _pid_alive(pid):
                continue
            live = _claude_live_start(pid)
            recorded = _claude_proc_start(rec.get('procStart'))
            if (not isinstance(live, tuple) or len(live) < 3 or live[2] != os.getuid() or recorded is None
                    or abs(live[0] - recorded) > 2):
                continue
            if _claude_marks_block(sid_lower, su, now):
                continue
            inp = _socket_rpc('surface.input_state', {'surface_id': surf_upper, 'workspace_id': ws_upper})
            if (not isinstance(inp, dict) or inp.get('waiting_on_human') is not False
                    or inp.get('blocks_typing') is not False
                    or inp.get('lifecycle') in ('needsInput', 'backgroundWorkPending')
                    or inp.get('state') in ('needs_input', 'waiting', 'waiting_on_human')
                    or str(inp.get('surface_id') or '').upper() != surf_upper
                    or str(inp.get('workspace_id') or '').upper() != ws_upper
                    or (late_idle and inp.get('lifecycle') != 'idle')):
                if not late_idle and isinstance(inp, dict) and inp.get('lifecycle') == 'needsInput' and inp.get('state') == 'dialog':
                    if hook_recs is None:
                        hook_recs = _claude_hook_sessions()
                    hrec = hook_recs.get(sid_lower)
                    if not (_claude_weekly_limit_failure(hrec)
                            and _claude_weekly_limit_idle(rec, hrec, by_surface[surf_upper], live, now)):
                        continue
                else:
                    continue
        # idle_at >= last_act keeps the sidebar's guard (aLast <= idleAt + 1) intact: a later turn still drops it
        overrides[surf_upper] = {
            'sid': sid_lower,
            'since': since_int,
            'last_act': int(math.ceil(last_act)),
            'idle_at': int(math.ceil(max(su, last_act))),
            'agent': 'claude',
        }
    return overrides


IDLE_AGENTS = ('codex', 'antigravity', 'claude')


def _idle_rows(ov):
    """The override rows of one tab: the override itself, then (agy /clear twice or more, 2026-12-05) every further
    confirmed row under 'more', sorted by conversation id, duplicates dropped. A single row is the override as is."""
    rows = [ov] + [m for m in (ov.get('more') if isinstance(ov.get('more'), list) else ())
                   if isinstance(m, dict) and (m.get('agent') or 'codex') == (ov.get('agent') or 'codex')]
    if len(rows) == 1:
        return [ov]
    out, seen = [], set()
    for row in sorted(rows, key=lambda r: str(r.get('sid') or '')):
        try:
            token_fields = (row['sid'], int(row['since']), int(row['last_act']), int(row['idle_at']))
        except (KeyError, TypeError, ValueError):
            return []  # one odd row: none of the tab's tokens (the sidebar keeps it working)
        if token_fields in seen:
            continue
        seen.add(token_fields)
        out.append(row)
    return out


def _idle_token(sid, ref, ov):
    agent = ov.get('agent') or 'codex'
    return 'idle: %s/%s|%s@%d,%d,%d,%s' % (sid, ref, ov['sid'], ov['since'], ov['last_act'], ov['idle_at'], agent)


def _surface_refs(ws):
    refs = {}
    for pane in ws.get('panes') or []:
        for s in pane.get('surfaces') or []:
            sid = str(s.get('id') or '').upper()
            ref = str(s.get('ref') or '').strip()
            if SURFACE_RE.match(sid) and ref:
                refs[sid] = re.sub(r'[;=|@,\s]', '', ref)
    return refs


def _valid_tree(d):
    if not isinstance(d, dict):
        return False
    windows = d.get('windows')
    if not isinstance(windows, list):
        return False
    for win in windows:
        if not isinstance(win, dict):
            return False
        workspaces = win.get('workspaces')
        if workspaces is None:
            continue
        if not isinstance(workspaces, list):
            return False
        for ws in workspaces:
            if not isinstance(ws, dict):
                return False
            panes = ws.get('panes')
            if panes is None:
                continue
            if not isinstance(panes, list):
                return False
            for pane in panes:
                if not isinstance(pane, dict):
                    return False
                surfaces = pane.get('surfaces')
                if surfaces is None:
                    continue
                if not isinstance(surfaces, list):
                    return False
                for s in surfaces:
                    if not isinstance(s, dict):
                        return False
    return True


def _extract_tree(tree):
    if _valid_tree(tree):
        return tree
    if isinstance(tree, dict) and _valid_tree(tree.get('result')):
        return tree['result']
    return None


def _workspaces(tree=None):
    d = _extract_tree(tree)
    if d is None:
        d = _extract_tree(_socket_rpc('system.tree', {'all': True}))
    if d is None:
        r = subprocess.run([CMUX, 'tree', '--json', '--id-format', 'both'], capture_output=True, text=True, timeout=5)
        try:
            parsed = json.loads(r.stdout or '{}')
        except (ValueError, RecursionError):
            return
        d = _extract_tree(parsed)
        if d is None:
            return
    for win in d.get('windows') or []:
        for ws in win.get('workspaces') or []:
            sids = []
            for pane in ws.get('panes') or []:
                for s in pane.get('surfaces') or []:
                    sid = str(s.get('id') or '').upper()
                    if SURFACE_RE.match(sid) and s.get('type', 'terminal') != 'browser':
                        sids.append((sid, str(s.get('title') or '')))
            yield ws, sids


def _active_providers(ws_entries, dump):
    if not isinstance(dump, dict) or not isinstance(dump.get('sessions'), list):
        return {}
    workspace_of = {sid: str(ws.get('id') or '').upper() for ws, tabs in ws_entries for sid, _ in tabs}
    active = {}
    for row in dump['sessions']:
        if not isinstance(row, dict) or row.get('pid_alive') is not True or row.get('state') == 'ended':
            continue
        sid = str(row.get('surface_id') or '').upper()
        workspace = str(row.get('workspace_id') or '').upper()
        kind = row.get('agent')
        if isinstance(kind, str) and kind.strip() and workspace and workspace_of.get(sid) == workspace:
            active.setdefault(sid, set()).add(kind.strip())
    return {sid: next(iter(kinds)) for sid, kinds in active.items() if len(kinds) == 1}


FOLDED_TOKEN = 'folded: 1'


def _desc_folded(desc):
    """True when a `models:` description carries the sidebar's ` ; folded: 1` part (workspace-groups.js
    isFoldedFromDesc): 형 folded that space's agent list and it must stay folded after reload / restart."""
    if not isinstance(desc, str) or not desc.startswith(PREFIX):
        return False
    return any(p.strip() == FOLDED_TOKEN for p in desc[len(PREFIX):].split(' ; '))


def _agy_hook_sessions():
    """cmux's ~/.cmuxterm/antigravity-hook-sessions.json `sessions` as {sid_lower: record} (fail closed)."""
    try:
        fd = os.open(AGY_HOOK_SESSIONS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > AGY_HOOK_LIMIT:
            return {}
        chunks, total = [], 0
        while total <= AGY_HOOK_LIMIT:
            b = os.read(fd, min(1 << 20, AGY_HOOK_LIMIT + 1 - total))
            if not b:
                break
            chunks.append(b)
            total += len(b)
    except OSError:
        return {}
    finally:
        os.close(fd)
    if total > AGY_HOOK_LIMIT:
        return {}
    try:
        data = json.loads(b''.join(chunks).decode('utf-8'))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    recs = data.get('sessions') if isinstance(data, dict) else None
    if not isinstance(recs, dict):
        return {}
    return {k.lower(): v for k, v in recs.items() if isinstance(k, str) and isinstance(v, dict)}


def _read_tail_bytes(path, limit=ROLLOUT_TAIL_BYTES):
    """Read at most `limit` trailing bytes from a regular user-owned non-symlink file; returns `(raw, start, mtime)`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None, 0, None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            return None, 0, None
        start = max(0, st.st_size - limit)
        os.lseek(fd, start, os.SEEK_SET)
        chunks, total = [], 0
        cap = limit + 1
        while total < cap:
            b = os.read(fd, min(65536, cap - total))
            if not b:
                break
            chunks.append(b)
            total += len(b)
        raw = b''.join(chunks)
        if len(raw) > limit:
            return None, 0, None
        return raw, start, st.st_mtime
    except OSError:
        return None, 0, None
    finally:
        os.close(fd)


def _claude_reply_marks_block(sid, at, now):
    """True when a live background-wait mark (`wait-<sid>.json`) or a newer prompt (`prompt-<sid>.json` after `at`)
    exists or cannot be safely read (fail closed)."""
    import common as cm
    for leaf, is_wait in (('wait-%s.json' % sid, True), ('prompt-%s.json' % sid, False)):
        try:
            paths = (cm.claude_state_path(leaf), os.path.join(cm.STATE, leaf))
        except OSError:
            return True
        for path in paths:
            if not os.path.lexists(path):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                return True
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > 65536:
                    return True
                mark = json.loads(os.read(fd, 65537).decode('utf-8'))
            except (OSError, ValueError, UnicodeDecodeError, RecursionError):
                return True
            finally:
                os.close(fd)
            t = mark.get('t') if isinstance(mark, dict) else None
            if not _num(t):
                return True
            if is_wait:
                if now - t <= CLAUDE_WAIT_STALE:
                    return True
            else:
                if t > at + 1:
                    return True
    return False


def _claude_reply_turn(transcript_path, completion_at):
    """Return a stable turn ID only when Claude's transcript tail proves a normal `end_turn` text reply with no newer
    user prompt, interruption, or tool call."""
    raw, start, mtime = _read_tail_bytes(transcript_path)
    if raw is None:
        return None
    lines = raw.decode('utf-8', 'replace').splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    last_end = None
    last_stop_ts = None
    last_activity_idx = -1
    for idx, line in enumerate(lines):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        otype = obj.get('type')
        if otype == 'assistant':
            msg = obj.get('message')
            if not isinstance(msg, dict):
                continue
            content = msg.get('content')
            has_tool_use = False
            has_text = False
            if isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    itype = item.get('type')
                    if itype == 'tool_use':
                        has_tool_use = True
                    elif itype == 'text' and isinstance(item.get('text'), str) and item['text'].strip():
                        has_text = True
            elif isinstance(content, str) and content.strip():
                has_text = True
            stop_reason = msg.get('stop_reason')
            if has_tool_use or (stop_reason is not None and stop_reason != 'end_turn'):
                last_activity_idx = idx
                continue
            if stop_reason == 'end_turn' and has_text:
                turn_id = msg.get('id') or obj.get('uuid')
                ev_ts = _parse_iso_utc(obj.get('timestamp'))
                if isinstance(turn_id, str) and turn_id.strip():
                    last_end = (turn_id.strip(), ev_ts, idx)
        elif otype == 'user':
            if not obj.get('isMeta'):
                last_activity_idx = idx
        elif otype == 'system' and obj.get('subtype') in ('stop_hook_summary', 'turn_duration'):
            st_ts = _parse_iso_utc(obj.get('timestamp'))
            if st_ts is not None:
                last_stop_ts = st_ts
    if not last_end or last_activity_idx > last_end[2]:
        return None
    turn_id, ev_ts, _ = last_end
    ref_ts = last_stop_ts if (last_stop_ts is not None and (ev_ts is None or last_stop_ts >= ev_ts)) else ev_ts
    if ref_ts is not None and -10 <= completion_at - ref_ts <= 30:
        return turn_id
    if ev_ts is not None and ev_ts <= completion_at + 10 and completion_at - ev_ts <= 120 and mtime is not None and abs(mtime - completion_at) <= 15:
        return turn_id
    return None


def _agy_reply_turn(transcript_path, completion_at):
    """Return a stable turn ID only when agy's transcript tail proves a completed text `PLANNER_RESPONSE` with no
    pending tool calls, no incomplete trailing write, and no newer user/tool activity."""
    raw, start, mtime = _read_tail_bytes(transcript_path)
    if not raw:
        return None
    lines = raw.decode('utf-8', 'replace').splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    # Find the last non-empty line in the tail; if it is still being written (malformed/incomplete JSON
    # or not a dict), defer the reply badge until the next clean read instead of falling back to an older turn.
    last_nonempty_idx = -1
    for idx in range(len(lines) - 1, -1, -1):
        if lines[idx].strip():
            last_nonempty_idx = idx
            break
    if last_nonempty_idx < 0:
        return None
    last_done = None
    last_activity_idx = -1
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            if idx == last_nonempty_idx:
                return None
            last_activity_idx = idx
            continue
        if not isinstance(obj, dict):
            if idx == last_nonempty_idx:
                return None
            last_activity_idx = idx
            continue
        otype = obj.get('type')
        status = obj.get('status')
        if otype == 'PLANNER_RESPONSE':
            tools = obj.get('tool_calls') or obj.get('toolCalls')
            content = obj.get('content')
            if status == 'DONE' and not tools and isinstance(content, str) and content.strip():
                created = obj.get('created_at')
                step_idx = obj.get('step_index')
                ev_ts = _parse_iso_utc(created)
                if isinstance(created, str) and created and isinstance(step_idx, int) and not isinstance(step_idx, bool):
                    last_done = ('agy:%d:%s' % (step_idx, created), ev_ts, idx)
                    continue
            last_activity_idx = idx
        elif otype in ('USER_INPUT', 'GENERIC') or (status is not None and status != 'DONE'):
            last_activity_idx = idx
    if not last_done or last_activity_idx > last_done[2]:
        return None
    turn_id, ev_ts, _ = last_done
    if ev_ts is not None and ev_ts <= completion_at + 10:
        if abs(completion_at - ev_ts) <= 30 or (completion_at - ev_ts <= 120 and mtime is not None and abs(mtime - completion_at) <= 15):
            return turn_id
    return None


def _input_state_ready(surface, workspace):
    inp = _socket_rpc('surface.input_state', {'surface_id': surface, 'workspace_id': workspace})
    return (isinstance(inp, dict) and inp.get('terminal') is True and inp.get('waiting_on_human') is False
            and inp.get('blocks_typing') is False and inp.get('lifecycle') in ('idle', 'running', 'unknown')
            and inp.get('state') not in ('needs_input', 'waiting', 'waiting_on_human', 'dialog')
            and str(inp.get('surface_id') or '').lower() == surface.lower()
            and str(inp.get('workspace_id') or '').lower() == workspace.lower())


def _reply_tokens(ws_entries, dump, now):
    import common as c
    from sidebar_completion import collect
    from tick_context import process_start

    if not isinstance(dump, dict) or not isinstance(dump.get('sessions'), list):
        return {}
    state_path = Path(c.STATE) / 'sidebar-completions.json'
    old = c.read_json(state_path) or {}
    codex_hooks = None
    claude_hooks = None
    agy_hooks = None

    def _verify_codex(row, sid, surface, workspace, pid, at):
        nonlocal codex_hooks
        if _codex_terminal_binding(surface.upper()) != (sid.lower(), pid):
            return False
        if codex_hooks is None:
            data = _read_json(CODEX_HOOK_SESSIONS)
            raw_hooks = (data or {}).get('sessions', {}) if isinstance(data, dict) else {}
            codex_hooks = ({k.lower(): v for k, v in raw_hooks.items() if isinstance(k, str) and isinstance(v, dict)}
                           if isinstance(raw_hooks, dict) else {})
        record = codex_hooks.get(sid.lower())
        if not isinstance(record, dict) or record.get('pid') != pid:
            return False
        if (str(record.get('surfaceId') or '').upper() != surface.upper()
                or str(record.get('workspaceId') or '').upper() != workspace.upper()
                or record.get('agentLifecycle') in ('needsInput', 'backgroundWorkPending')
                or record.get('runtimeStatus') in ('needsInput', 'waiting')
                or record.get('hadPendingBackgroundWorkAtStop') is True
                or _is_waiting_state(row.get('state'))):
            return False
        generation = (record.get('pidStartSeconds'), record.get('pidStartMicroseconds'))
        if not all(type(v) is int for v in generation) or process_start(pid) != (*generation, os.getuid()):
            return False
        transcript = row.get('transcript_path')
        if (not isinstance(transcript, str) or not transcript or not isinstance(record.get('transcriptPath'), str)
                or os.path.realpath(transcript) != os.path.realpath(record['transcriptPath'])):
            return False
        path = Path(os.path.realpath(transcript))
        if ((HOME / '.codex' / 'sessions').resolve() not in path.parents
                or not path.name.lower().endswith('-' + sid.lower() + '.jsonl')):
            return False
        expected = record.get('activePromptTurnId') or record.get('lastPromptTurnId') or ''
        turn = _rollout_reply_turn(path, expected, at)
        if not turn:
            return False
        return turn if _input_state_ready(surface, workspace) else False

    def _verify_claude(row, sid, surface, workspace, pid, at):
        nonlocal claude_hooks
        if _is_waiting_state(row.get('state')):
            return False
        if claude_hooks is None:
            claude_hooks = _claude_hook_sessions()
        record = claude_hooks.get(sid.lower())
        if not isinstance(record, dict) or record.get('pid') != pid or isinstance(record.get('pid'), bool):
            return False
        up = record.get('updatedAt')
        if (str(record.get('surfaceId') or '').upper() != surface.upper()
                or str(record.get('workspaceId') or '').upper() != workspace.upper()
                or record.get('hookEventName') != 'Stop'
                or record.get('agentLifecycle') != 'idle'
                or record.get('runtimeStatus') != 'idle'
                or record.get('turnSettled') is not True
                or record.get('hadPendingBackgroundWorkAtStop') is True
                or not _num(up) or abs(up - at) > 10):
            return False
        generation = (record.get('pidStartSeconds'), record.get('pidStartMicroseconds'))
        if not all(type(v) is int for v in generation) or process_start(pid) != (*generation, os.getuid()):
            return False
        if _claude_reply_marks_block(sid.lower(), at, now):
            return False
        session_file = _claude_session_file(pid)
        if isinstance(session_file, dict) and str(session_file.get('sessionId') or '').lower() == sid.lower():
            if session_file.get('waitingFor') not in (None, '') or session_file.get('status') in ('waiting', 'needs_input'):
                return False
        transcript = row.get('transcript_path')
        if (not isinstance(transcript, str) or not transcript or not isinstance(record.get('transcriptPath'), str)
                or os.path.realpath(transcript) != os.path.realpath(record['transcriptPath'])):
            return False
        path = Path(os.path.realpath(transcript))
        if ((HOME / '.claude' / 'projects').resolve() not in path.parents
                or path.name.lower() != sid.lower() + '.jsonl'):
            return False
        turn = _claude_reply_turn(path, at)
        if not turn:
            return False
        return turn if _input_state_ready(surface, workspace) else False

    def _verify_agy(row, sid, surface, workspace, pid, at):
        nonlocal agy_hooks
        if _is_waiting_state(row.get('state')):
            return False
        if agy_hooks is None:
            agy_hooks = _agy_hook_sessions()
        record = agy_hooks.get(sid.lower())
        if not isinstance(record, dict) or record.get('pid') != pid or isinstance(record.get('pid'), bool):
            return False
        up = record.get('updatedAt')
        if (str(record.get('surfaceId') or '').upper() != surface.upper()
                or str(record.get('workspaceId') or '').upper() != workspace.upper()
                or record.get('hookEventName') != 'Stop'
                or record.get('agentLifecycle') in ('needsInput', 'backgroundWorkPending')
                or record.get('runtimeStatus') in ('needsInput', 'waiting')
                or record.get('hadPendingBackgroundWorkAtStop') is True
                or not _num(up) or abs(up - at) > 10):
            return False
        generation = (record.get('pidStartSeconds'), record.get('pidStartMicroseconds'))
        if not all(type(v) is int for v in generation) or process_start(pid) != (*generation, os.getuid()):
            return False
        try:
            import agy_esc_idle
            if agy_esc_idle._wait_marker_blocks(surface.upper()):
                return False
            if agy_esc_idle.confirmed_idle(surface.upper(), sid, pid, up, now=now):
                return False
            # a /swarm coordinator's Stop while its workers still work is not a finished reply (2026-12-03)
            import agy_swarm
            if agy_swarm.has_swarm(sid) and agy_swarm.display_active(sid, pid, generation, now=now):
                return False
        except Exception:
            return False
        transcript = row.get('transcript_path')
        if (not isinstance(transcript, str) or not transcript or not isinstance(record.get('transcriptPath'), str)
                or os.path.realpath(transcript) != os.path.realpath(record['transcriptPath'])):
            return False
        path = Path(os.path.realpath(transcript))
        brain_root = (HOME / '.gemini' / 'antigravity-cli' / 'brain').resolve()
        if brain_root not in path.parents or not any(p.name.lower() == sid.lower() for p in path.parents):
            return False
        turn = _agy_reply_turn(path, at)
        if not turn:
            return False
        return turn if _input_state_ready(surface, workspace) else False

    def verify(row, occurred_ms):
        sid, surface, workspace, pid = (row[k] for k in ('session_id', 'surface_id', 'workspace_id', 'pid'))
        at = occurred_ms / 1000
        if at > now or now - at > 75 or _parse_working_since(row.get('state')) > at:
            return False
        agent = row.get('agent')
        if agent == 'codex':
            return _verify_codex(row, sid, surface, workspace, pid, at)
        if agent == 'claude':
            return _verify_claude(row, sid, surface, workspace, pid, at)
        if agent == 'antigravity':
            return _verify_agy(row, sid, surface, workspace, pid, at)
        return False

    state, tokens = collect(old if isinstance(old, dict) else {}, HOME / '.cmuxterm' / 'events.jsonl',
                            ws_entries, dump, verify, _parse_working_since)
    if state != old:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        c.write_file_atomic(state_path, json.dumps(state, separators=(',', ':')).encode('utf-8'))
    return tokens


def _desc_read_replies(desc):
    """Return ordered deduplicated `read-reply:` keys present in a `models:` description."""
    if not isinstance(desc, str) or not desc.startswith(PREFIX):
        return []
    out, seen = [], set()
    for part in desc[len(PREFIX):].split(' ; '):
        trimmed = part.strip()
        if trimmed.lower().startswith('read-reply:'):
            key = trimmed[len('read-reply:'):].strip()
            low = key.lower()
            if key and low not in seen:
                seen.add(low)
                out.append(key)
    return out


def _unread_reply_keys(parts):
    """Return lowercase `<surface>|<sid>@<seq>` keys for unread `reply:` tokens in parts."""
    keys = set()
    for part in parts:
        if not isinstance(part, str) or not part.startswith('reply: ') or not part.endswith(',0'):
            continue
        body = part[len('reply: '):]
        head, sep, _ = body.partition(',')
        if sep and head:
            keys.add(head.lower())
    return keys


def _latest_workspace_descriptions():
    """Fetch fresh `{workspace_id: description}` right before writing to avoid clobbering sidebar clicks/folds."""
    res = _socket_rpc('workspace.list')
    if not isinstance(res, dict) or not isinstance(res.get('workspaces'), list):
        return None
    out = {}
    for ws in res['workspaces']:
        if isinstance(ws, dict) and ws.get('id'):
            out[ws['id']] = ws.get('description') or ''
    return out


def _desc_managed_parts(desc):
    """Return Python-managed tokens from a `models:` description (excluding UI `folded:` and `read-reply:` tokens)."""
    if not isinstance(desc, str) or not desc.startswith(PREFIX):
        return []
    out = []
    for raw_part in desc[len(PREFIX):].split(' ; '):
        part = raw_part.strip()
        if not part:
            continue
        low = part.lower()
        if low.startswith('folded:') or low.startswith('read-reply:'):
            continue
        out.append(part)
    return out


def _merge_workspace_description(base_parts, start_desc, have):
    """Merge live folded/read-reply tokens from `have` onto `base_parts`; returns None for user-owned descriptions."""
    if have and not have.startswith(PREFIX):
        return None  # the user's own description
    # If Python-managed tokens (models/idle/reply) have not changed at all, skip writing completely:
    # never issue a standalone set-description just to prune an old read-reply token (piggyback pruning
    # only when Python-managed tokens actually change).
    if _desc_managed_parts(have) == base_parts:
        return have
    start_rr = {k.lower() for k in _desc_read_replies(start_desc)}
    unread_keys = _unread_reply_keys(base_parts)
    have_rr = _desc_read_replies(have)
    parts = list(base_parts)
    if _desc_folded(have):
        parts.append(FOLDED_TOKEN)  # the sidebar's folded agent list (2026-11-30): keep it across rewrites
    for rr_key in have_rr:
        low = rr_key.lower()
        if low not in start_rr or low in unread_keys:
            parts.append('read-reply: ' + rr_key)
    return (PREFIX + ' ' + ' ; '.join(parts)) if parts else ''


def _acquire_desc_write_lock(timeout=1.0):
    """Acquire a short exclusive lock serializing workspace description re-read + write across ticks."""
    import fcntl
    lock_path = DIR.parent / 'workspace-desc.lock'
    fd = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            os.close(fd)
            return None
        if stat.S_IMODE(st.st_mode) != 0o600:
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        deadline = time.monotonic() + max(0.05, float(timeout))
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return None
                time.sleep(0.02)
    except OSError:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        return None


def _release_desc_write_lock(fd):
    if fd is None:
        return
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def tick(now=None, tree=None):
    ws_entries = list(_workspaces() if tree is None else _workspaces(tree=tree))
    active_sids = {sid for _, sids in ws_entries for sid, _ in sids}
    dump = _socket_rpc('chat.sessions.dump') if active_sids else None
    providers = _active_providers(ws_entries, dump)
    known = _known(active_sids=active_sids, now=now, providers=providers)
    try:
        replies = _reply_tokens(ws_entries, dump, time.time() if now is None else now)
    except (OSError, ValueError, TypeError, AttributeError):
        replies = {}
    try:
        needs = _claude_choice_waits(dump)
    except Exception:
        needs = {}
    overrides = {}
    for finder in (_codex_idle_overrides, _agy_idle_overrides, _claude_idle_overrides):
        try:
            found = finder(now, dump=dump)
        except Exception:
            found = {}
        for surf, ov in (found.items() if isinstance(found, dict) else ()):
            if isinstance(ov, dict) and (ov.get('agent') or 'codex') in IDLE_AGENTS:
                overrides.setdefault(surf, ov)  # one token per tab; the dump conflict checks keep them apart
    if not ws_entries:
        return
    latest_descs = _latest_workspace_descriptions()
    if latest_descs is None:
        # Fail closed: never overwrite host workspace descriptions from stale tree cache when live list failed.
        return
    for ws, sids in ws_entries:
        wid = ws.get('id')
        if not wid or wid not in latest_descs:
            continue
        base_parts = []
        refs = _surface_refs(ws) if overrides else {}
        for sid, title in sids:
            lab = label(known.get(sid, (0, ''))[1])
            if lab:
                # matched in the sidebar by the surface id prefix OR the tab title (2026-11-23: id alone did not match)
                title = re.sub(r'[;=|]', ' ', title).strip()[:60]
                parts_entry = '%s|%s=%s' % (sid[:8], title, lab)
                base_parts.append(parts_entry)
        for sid, _title in sids:
            ov = overrides.get(sid)
            if ov:
                for one in _idle_rows(ov):
                    base_parts.append(_idle_token(sid, refs.get(sid, ''), one))
            if sid in replies:
                base_parts.append(replies[sid])
            if sid in needs:
                base_parts.append(NEEDS_TOKEN % (sid, needs[sid]))
        start_desc = ws.get('description') or ''
        have = latest_descs[wid]
        want = _merge_workspace_description(base_parts, start_desc, have)
        if want is None or have == want:
            continue
        # Serialize and re-read live workspace description immediately before writing this workspace
        # so clicks between the initial scan and individual write cannot be clobbered.
        lock_fd = _acquire_desc_write_lock()
        if lock_fd is None:
            continue
        try:
            fresh_descs = _latest_workspace_descriptions()
            if fresh_descs is None or wid not in fresh_descs:
                continue
            fresh_have = fresh_descs[wid]
            fresh_want = _merge_workspace_description(base_parts, start_desc, fresh_have)
            if fresh_want is None or fresh_have == fresh_want:
                continue
            if fresh_want:
                args = [CMUX, 'workspace-action', '--action', 'set-description', '--workspace', wid, '--description', fresh_want]
            else:
                args = [CMUX, 'workspace-action', '--action', 'clear-description', '--workspace', wid]
            subprocess.run(args, capture_output=True, text=True, timeout=5)
        finally:
            _release_desc_write_lock(lock_fd)


if __name__ == '__main__':
    tick()
