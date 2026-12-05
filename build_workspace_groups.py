# -*- coding: utf-8 -*-
"""Build ~/.config/cmux/sidebars/workspace-groups.js from cmux's official workspaces.js template
(built-in behaviour: drag to reorder, groups, multi-select, pin, close, rename, read marks)
plus 형's 3-tier additions: search box, top "working" section, single-line "spaces" list,
and bottom "agents" section for the selected workspace."""
import os
import sys

tpl_path, out_path = sys.argv[1], sys.argv[2]
s = open(tpl_path, encoding='utf-8').read()


def rep(old, new, count=1):
    global s
    if s.count(old) < 1:
        raise SystemExit('missing: ' + old[:60])
    s = s.replace(old, new, count)


HEADER = r'''// workspace-groups (2026-12-01 형): cmux 공식 workspaces.js 템플릿(드래그로 순서 바꾸기, 그룹, 여러 개 선택,
// 고정, 닫기, 이름 바꾸기, 읽음 표시 = 기본 사이드바 기능) 위에 허더식 3단 구성과 폴더 펼침을 얹었어요.
//   맨 위 검색칸: 공간·탭 이름 걸러 보기.
//   working 칸: 작업 중(◐)·기다림(!)·답변 왔는데 안 본(✓) 세션만 공간별로 묶어 올려요.
//   spaces 칸: 형이 드래그한 순서 그대로. 폴더/꺾쇠를 누르면 그 공간의 열린 세션을 아래에 접고 펴요(folded: 1 유지).
//   agents 칸: 현재 선택한 공간의 열린 에이전트 전체를 보여 줘요(working에 올라간 세션 포함).
//   cmux sidebar select workspace-groups

// --- 형's agent view ---------------------------------------------------------------
const RED = "#FF453A";
// 회사 색: 클랭노치 앱과 같게 (2026-11-23 형) Codex 파랑 0.2/0.5/1.0, agy 청록 0.06/0.84/0.63; 미지정 중립 회색
const CO = { cld: "#E08A6B", cdx: "#3380FF", agy: "#0FD6A1", oth: "#9A9FA8" };
const RANK = { needs_input: 0, working: 1, done: 2, idle: 3 };
const SYM = { needs_input: "!", working: "◐", done: "✓", idle: "○" };
const WORD = { needs_input: "기다림", working: "working", done: "waiting", idle: "idle" };
const SYM_COLOR = { needs_input: RED, working: "#F2F2F2", done: "#34C759", idle: "#6B6F79" };
const epoch = () => data.clock()?.epoch ?? 0;

function fmt(secs) {
  const s = Math.max(0, Math.floor(secs));
  if (s < 60) return s + "s";
  const m = Math.floor(s / 60);
  if (m < 60) return m + "m";
  const h = Math.floor(m / 60);
  if (h < 48) return h + "h";
  return Math.floor(h / 24) + "d";
}

function company(a, model) {
  const k = String((a && (a.kind || a.name)) || "").toLowerCase();
  const m = String(model || "");
  if (k.includes("codex")) return "cdx";
  if (k.includes("antigravity") || k.includes("gemini") || k.includes("agy")) return "agy";
  if (k.includes("claude")) return "cld";
  if (/^(ops|snt|hku|fab)/.test(m)) return "cld";
  if (/^(sol|ast|lun)/.test(m)) return "cdx";
  if (/^(nen|neo|arg|crb|hyd|fls|orc)/.test(m)) return "agy";
  return "oth";
}

// `models: AA8F4CEC|main-agent=ops5.5·md ; ...` in the workspace description
// Optional verified 3-provider idle overrides from surface_models.py appear as
// ` ; idle: <SURFACE_UUID>/<SURFACE_REF>|<SESSION_ID>@<SINCE>,<LAST_ACT>,<IDLE_AT>,<AGENT>`
// (4th field is `codex` / `antigravity` / `claude`; legacy 3-field tokens remain accepted as `codex`).
function modelMap(w) {
  const d = String(w.description || "");
  const byId = {};
  const byTitle = {};
  if (!d.startsWith("models:")) return { byId, byTitle };
  for (const part of d.slice(7).split(" ; ")) {
    const trimmed = part.trim();
    if (!trimmed || trimmed.startsWith("idle:") || trimmed.startsWith("folded:")) continue;
    const eq = trimmed.lastIndexOf("=");
    if (eq < 0) continue;
    const key = trimmed.slice(0, eq).trim();
    const lab = trimmed.slice(eq + 1).trim();
    const bar = key.indexOf("|");
    const id = (bar >= 0 ? key.slice(0, bar) : key).toUpperCase();
    const title = bar >= 0 ? key.slice(bar + 1).trim() : "";
    if (id) byId[id] = lab;
    if (title) byTitle[title] = lab;
  }
  return { byId, byTitle };
}

const IDLE_AGENTS = ["codex", "antigravity", "claude"];

// which idle-token agent a cmux agent row is: "" when cmux gave no kind/name (old Codex rows), "other" for the rest
function idleAgentOf(a) {
  const k = String(a.kind || a.name || "").toLowerCase();
  if (!k) return "";
  if (k.includes("codex")) return "codex";
  if (k.includes("antigravity") || k.includes("gemini") || k.includes("agy")) return "antigravity";
  if (k.includes("claude")) return "claude";
  return "other";
}

// ` ; needs: <SURFACE_UUID>|<SESSION_ID>,claude` (surface_models.py, 2026-12-05): a Claude tab waiting on a real
// choice menu (weekly limit) that cmux itself shows as idle.
function needsMap(w) {
  const d = String(w.description || "");
  const out = [];
  if (!d.startsWith("models:")) return out;
  for (const part of d.slice(7).split(" ; ")) {
    const m = /^needs:\s*([0-9A-Fa-f-]{36})\|([0-9A-Fa-f-]{36}),claude$/.exec(part.trim());
    if (m) out.push({ surfUuid: m[1].toUpperCase(), sid: m[2].toLowerCase() });
  }
  return out;
}

function needsIn(needs, a, tab) {
  // only over a row cmux shows idle: an answered menu turns the row working before the next tick drops the token
  if (!needs.length || !a || a.status !== "idle" || idleAgentOf(a) !== "claude") return false;
  const aid = String(a.id || "").trim().toLowerCase();
  const ids = new Set([a.surfaceId, tab && tab.surfaceId, a.panelId, tab && tab.id]
    .map((v) => String(v || "").trim().toUpperCase()).filter(Boolean));
  return needs.some((n) => ids.has(n.surfUuid)
    && (aid === n.sid || aid.endsWith(":" + n.sid) || aid.endsWith("/" + n.sid)));
}

function idleMap(w) {
  const d = String(w.description || "");
  const out = [];
  if (!d.startsWith("models:")) return out;
  for (const part of d.slice(7).split(" ; ")) {
    const trimmed = part.trim();
    if (!trimmed.startsWith("idle:")) continue;
    const body = trimmed.slice(5).trim();
    const bar = body.indexOf("|");
    const at = body.lastIndexOf("@");
    if (bar <= 0 || at <= bar) continue;
    const surfPart = body.slice(0, bar).trim();
    const sid = body.slice(bar + 1, at).trim().toLowerCase();
    const fields = body.slice(at + 1).trim().split(",");
    if (fields.length !== 3 && fields.length !== 4) continue;
    const agent = fields.length === 4 ? fields[3].trim().toLowerCase() : "codex";
    if (!IDLE_AGENTS.includes(agent)) continue;
    const nums = fields.slice(0, 3).map((x) => Number(x));
    if (nums.some((n) => !Number.isFinite(n) || n < 0)) continue;
    const slash = surfPart.indexOf("/");
    const surfUuid = (slash >= 0 ? surfPart.slice(0, slash) : surfPart).trim().toUpperCase();
    const surfRef = (slash >= 0 ? surfPart.slice(slash + 1) : "").trim().toLowerCase();
    if (!surfUuid || !sid || nums[1] <= 0 || nums[2] <= 0) continue;
    out.push({ surfUuid, surfRef, sid, since: nums[0], lastAct: nums[1], idleAt: nums[2], agent });
  }
  return out;
}

function lookupModel(models, a, tab) {
  for (const v of [a.surfaceId, tab && tab.surfaceId, a.panelId, tab && tab.id]) {
    const k = String(v || "").toUpperCase().replace(/^SURFACE:/, "").slice(0, 8);
    if (k && models.byId[k]) return models.byId[k];
  }
  const t = tab ? String(tab.title || "").trim() : "";
  return (t && models.byTitle[t]) || "";
}

// Another row of the same tab is out of the way when it ended, is idle, or is itself a working row that its own
// idle: token covers (agy /clear twice or more leaves one stuck row per conversation it left, 2026-12-05) and has
// no running child. A waiting row, or a working row no token covers, keeps the tab as it is.
function _otherRowSettled(overrides, other, tab) {
  if (!other || other.status === "ended" || other.status === "idle") return true;
  if (other.status !== "working" || (other.children ?? []).some((c) => c && c.running)) return false;
  return _matchesIdleOverride(overrides, other, tab) !== null;
}

function lookupIdleOverride(overrides, a, tab, slotAgents) {
  if (!overrides.length || !a || a.status !== "working") return null;
  if ((a.children ?? []).some((c) => c && c.running)) return null;
  if ((slotAgents ?? []).some((other) => other !== a && !_otherRowSettled(overrides, other, tab))) {
    return null;
  }
  return _matchesIdleOverride(overrides, a, tab);
}

// The idle: token of exactly this working row (agent, tab, conversation and its stamps), or null. One row only: the
// other rows of the tab are lookupIdleOverride's to check.
function _matchesIdleOverride(overrides, a, tab) {
  if (!overrides.length || !a || a.status !== "working") return null;
  const kind = idleAgentOf(a);
  const aSince = Number(a.sinceEpoch) || 0;
  const aLast = Number(a.lastActivityAt) || 0;
  if (aSince <= 0 && aLast <= 0) return null;
  const aid = String(a.id || "").trim().toLowerCase();
  if (!aid) return null;
  const ids = [a.surfaceId, tab && tab.surfaceId, a.panelId, tab && tab.id]
    .map((v) => String(v || "").trim())
    .filter(Boolean);
  if (!ids.length) return null;
  const idsUp = new Set(ids.map((v) => v.toUpperCase()));
  const idsLow = new Set(ids.map((v) => v.toLowerCase()));
  for (const ov of overrides) {
    // a Codex token (3 fields) keeps its old rule: any row cmux did not mark as another agent; agy / Claude tokens
    // need a row of exactly that agent
    if (ov.agent === "codex" ? (kind && kind !== "codex") : kind !== ov.agent) continue;
    const surfMatch = idsUp.has(ov.surfUuid) || (ov.surfRef && idsLow.has(ov.surfRef));
    if (!surfMatch) continue;
    const sidMatch = aid === ov.sid || aid.endsWith(":" + ov.sid) || aid.endsWith("/" + ov.sid);
    if (!sidMatch) continue;
    if (ov.since > 0 && aSince > 0 && Math.abs(aSince - ov.since) > 2) continue;
    if (aSince > 0 && aSince > ov.idleAt + 1) continue;
    if (aLast > 0 && (aLast > ov.lastAct + 1 || aLast > ov.idleAt + 1)) continue;
    return ov;
  }
  return null;
}

// One row per terminal tab: the newest session in that tab wins, ended sessions are dropped.
const [readReplies, setReadReplies] = signal([]);
const REPLY = /^reply: ([0-9a-f-]{36})\|([0-9a-f-]{36})@([1-9][0-9]{0,14}),(\d{13}),([01])$/i;
const READ_REPLY = /^read-reply:\s*(\S+)$/i;

function pendingReadReplyTokens(description, readKeys) {
  const readSet = new Set(readKeys.map((k) => String(k || "").toLowerCase()));
  const existing = new Set();
  const pending = [];
  for (const part of description.slice(7).split(" ; ")) {
    const trimmed = part.trim();
    const rr = READ_REPLY.exec(trimmed);
    if (rr) {
      existing.add(rr[1].toLowerCase());
      continue;
    }
    const found = REPLY.exec(trimmed);
    if (!found || found[5] === "1") continue;
    const key = (found[1] + "|" + found[2] + "@" + found[3]).toLowerCase();
    if (readSet.has(key) && !pending.includes(key)) pending.push(key);
  }
  return pending.filter((key) => !existing.has(key));
}

function replyIn(w, a, tab, slotAgents, idleOverride, overrides) {
  const surface = String(_resolveSurfaceId(a, tab) || "").toLowerCase();
  if (!surface || (a.status !== "idle" && !idleOverride) || !IDLE_AGENTS.includes(idleAgentOf(a))
      || (a.children ?? []).some((child) => child && child.running)) return null;
  // a row its own idle: token covers (left behind by agy /clear) does not hold the finished reply back (2026-12-05)
  const ovs = overrides ?? idleMap(w);
  if ((slotAgents ?? []).some((other) => other !== a && !_otherRowSettled(ovs, other, tab))) return null;
  const desc = String(w.description || "");
  if (!desc.startsWith("models:")) return null;
  const sid = String(a.id || "").replace(/^(?:codex|claude|antigravity|agy)[:/]/i, "").toLowerCase();
  for (const part of desc.slice(7).split(" ; ")) {
    const found = REPLY.exec(part.trim());
    if (!found || found[1].toLowerCase() !== surface || found[2].toLowerCase() !== sid) continue;
    const at = Number(found[4]);
    if (a.status === "working" && (!Number(a.sinceEpoch) || Number(a.sinceEpoch) * 1000 > at
        || (Number(a.lastActivityAt) || 0) * 1000 > at + 2000)) return null;
    const key = surface + "|" + sid + "@" + found[3];
    return {key, at, seen: found[5] === "1" || readReplies().includes(key)};
  }
  return null;
}

let pendingFocus = null;

function cancelPendingFocus(wsId) {
  if (!pendingFocus) return;
  if (!wsId || pendingFocus.wsId !== wsId) pendingFocus = null;
}

function _resolveSurfaceId(a, tab) {
  return (tab && tab.surfaceId) || (a && a.panelId) || (tab && tab.id) || (a && a.surfaceId) || "";
}

function _focusedTabSurface(ws) {
  const ft = ((ws && ws.tabs) || []).find((t) => t && t.focused === true);
  return ft ? String(ft.surfaceId || ft.id || "") : "";
}

function _matchesTabSurface(tab, targetSurface) {
  if (!tab || !targetSurface) return false;
  const want = String(targetSurface).toLowerCase();
  const sid = String(tab.surfaceId || "").toLowerCase();
  const tid = String(tab.id || "").toLowerCase();
  return (sid && sid === want) || (tid && tid === want);
}

function syncPendingFocus() {
  const pf = pendingFocus;
  if (!pf) return 0;
  const now = epoch();
  if (pf.attempts >= 2 || (now > 0 && pf.at > 0 && now - pf.at >= 4)) {
    pendingFocus = null;
    return 0;
  }
  const wsList = data.workspaces() ?? [];
  const hostSelected = typeof data.selectedId === "function" ? data.selectedId() : null;
  const targetWs = wsList.find((w) => w.id === pf.wsId);
  if (!targetWs) {
    pendingFocus = null;
    return 0;
  }
  if (hostSelected && hostSelected !== pf.wsId && hostSelected !== pf.originWsId) {
    pendingFocus = null;
    return 0;
  }
  const activeWs = wsList.find((w) => w && w.selected === true) || null;
  if (activeWs && activeWs.id !== pf.wsId && activeWs.id !== pf.originWsId) {
    pendingFocus = null;
    return 0;
  }
  const hostMatches = !hostSelected || hostSelected === pf.wsId;
  const wsMatches = targetWs.selected === true;
  if (!hostMatches || !wsMatches) {
    if (pf.seenSelected) pendingFocus = null;
    return 0;
  }
  pf.seenSelected = true;
  const tabs = targetWs.tabs ?? [];
  const tab = tabs.find((t) => _matchesTabSurface(t, pf.surfaceId));
  if (tab && tab.focused === true) {
    pendingFocus = null;
    return 0;
  }
  const focusedTab = tabs.find((t) => t && t.focused === true);
  if (focusedTab) {
    const focusedId = String(focusedTab.surfaceId || focusedTab.id || "").toLowerCase();
    const prevLower = String(pf.prevFocusedSurface || "").toLowerCase();
    if (focusedId) {
      if (prevLower && focusedId !== prevLower) {
        pendingFocus = null;
        return 0;
      }
      if (!prevLower) {
        if (pf.attempts > 0) {
          pendingFocus = null;
          return 0;
        }
        pf.prevFocusedSurface = focusedId;
      }
    }
  }
  pf.attempts += 1;
  cmux("surface.focus", { surface_id: pf.surfaceId, workspace_id: pf.wsId });
  if (pf.attempts >= 2) pendingFocus = null;
  return pf.attempts;
}

const pendingFocusWatcher = typeof computed === "function" ? computed(() => {
  if (typeof data.selectedId === "function") data.selectedId();
  data.workspaces();
  epoch();
  return syncPendingFocus();
}) : null;

function openAgentRow(row) {
  const targetSurface = _resolveSurfaceId(row.a, row.tab) || row.surfaceId || "";
  const wsList = data.workspaces() ?? [];
  const hostSelected = typeof data.selectedId === "function" ? data.selectedId() : null;
  const currentWs = wsList.find((w) => w && w.selected === true) || null;
  const targetWsNow = wsList.find((w) => w && w.id === row.ws.id) || row.ws;
  const originWsId = (hostSelected && hostSelected !== row.ws.id)
    ? hostSelected
    : ((currentWs && currentWs.id !== row.ws.id) ? currentWs.id : (hostSelected || (currentWs && currentWs.id) || null));
  const alreadySelected = hostSelected
    ? (hostSelected === row.ws.id && (!targetWsNow || targetWsNow.selected !== false))
    : !!(targetWsNow && targetWsNow.selected);
  const prevFocusedSurface = _focusedTabSurface(targetWsNow);
  if (!alreadySelected) {
    selectWorkspace(row.ws.id);
  }
  if (!targetSurface) {
    pendingFocus = null;
    return;
  }
  cmux("surface.focus", { surface_id: targetSurface, workspace_id: row.ws.id });
  if (!alreadySelected) {
    pendingFocus = {
      wsId: row.ws.id,
      originWsId,
      surfaceId: targetSurface,
      prevFocusedSurface,
      at: epoch(),
      attempts: 0,
      seenSelected: false,
    };
  } else {
    pendingFocus = null;
  }
  if (!row.reply || row.reply.seen) return;
  const workspace = wsList.find((item) => item.id === row.ws.id);
  if (!workspace) return;
  const targetLower = String(targetSurface).toLowerCase();
  const current = agentsOf(workspace).find((item) => {
    const itemSurf = _resolveSurfaceId(item.a, item.tab) || item.surfaceId || "";
    return String(itemSurf).toLowerCase() === targetLower
      && item.reply && item.reply.key === row.reply.key && !item.reply.seen;
  });
  if (!current) return;
  const nextRead = [...readReplies().slice(-255), row.reply.key];
  const nextDesc = buildNextDescription(workspace, nextRead, row.reply.key);
  if (nextDesc) {
    _recordDescSyncSent(row.ws.id, String(workspace.description || ""), nextDesc);
    cmux("workspace.action", { action: "set_description", workspace_id: row.ws.id, description: nextDesc });
  }
  setReadReplies(nextRead);
}

function agentsOf(w) {
  if (!w) return [];
  const models = modelMap(w);
  const overrides = idleMap(w);
  const needs = needsMap(w);
  const slotMap = new Map();
  for (const a of w.agents ?? []) {
    if (a.status === "ended") continue;
    const slot = a.panelId || a.surfaceId || a.id;
    if (!slotMap.has(slot)) slotMap.set(slot, []);
    slotMap.get(slot).push(a);
  }
  const out = [];
  for (const [slot, slotAgents] of slotMap.entries()) {
    let best = null;
    let bestRank = Infinity;
    let bestRecency = -Infinity;
    for (const a of slotAgents) {
      const tab = (w.tabs ?? []).find((t) => t.id === a.panelId || (a.panelId && t.surfaceId === a.panelId) || (a.surfaceId && t.surfaceId === a.surfaceId));
      const surfaceId = _resolveSurfaceId(a, tab);
      const model = lookupModel(models, a, tab);
      const co = company(a, model);
      const ov = lookupIdleOverride(overrides, a, tab, slotAgents);
      const reply = replyIn(w, a, tab, slotAgents, ov, overrides);
      const st = needsIn(needs, a, tab) ? "needs_input"
        : (reply && !reply.seen ? "done" : (ov ? "idle" : (a.status === "idle" && tab && tab.hasUnread ? "done" : a.status)));
      const rank = RANK[st] ?? 4;
      const recency = Math.max(Number(a.lastActivityAt) || 0, Number(a.sinceEpoch) || 0);
      const t = reply ? reply.at / 1000 : (ov ? (ov.idleAt || a.lastActivityAt || a.sinceEpoch || 0) : (a.sinceEpoch || a.lastActivityAt || 0));
      if (!best || rank < bestRank || (rank === bestRank && (recency > bestRecency || (recency === bestRecency && t > best.t)))) {
        best = {
          key: w.id + ":" + slot,
          ws: w,
          a,
          tab,
          surfaceId,
          title: (tab && tab.title) || w.title,
          model: model || co,
          co,
          reply,
          t,
          st,
        };
        bestRank = rank;
        bestRecency = recency;
      }
    }
    if (best) out.push(best);
  }
  out.sort((x, y) => (RANK[x.st] ?? 4) - (RANK[y.st] ?? 4) || y.t - x.t);
  return out;
}

const ACTIVE = (e) => e.st === "working" || e.st === "needs_input" || e.st === "done";
const [query, setQuery] = signal("");
const qlow = () => query().trim().toLowerCase();
const searching = () => qlow().length > 0;

const active = computed(() => {
  const q = qlow();
  const out = (data.workspaces() ?? []).flatMap(agentsOf).filter(ACTIVE)
    .filter((e) => !q || String(e.title).toLowerCase().includes(q) || String(e.ws.title).toLowerCase().includes(q));
  out.sort((x, y) => (RANK[x.st] ?? 4) - (RANK[y.st] ?? 4) || y.t - x.t);
  return out;
});

// working section, middle option (2026-11-23 형): one line per space, its active sessions indented under it
const activeGroups = computed(() => {
  const byWs = new Map();
  for (const e of active()) {
    if (!byWs.has(e.ws.id)) byWs.set(e.ws.id, { id: e.ws.id, w: e.ws, list: [] });
    byWs.get(e.ws.id).list.push(e);
  }
  const out = Array.from(byWs.values());
  const best = (g) => Math.min(...g.list.map((e) => RANK[e.st] ?? 4));
  out.sort((x, y) => best(x) - best(y) || Math.max(...y.list.map((e) => e.t)) - Math.max(...x.list.map((e) => e.t)));
  return out;
});

function activeGroupBlock(g) {
  return VStack({ spacing: 1 }, [
    HStack({ spacing: 6 }, [
      Text(() => g().w.title).font(11).monospaced().weight("semibold")
        .color(() => (g().w.selected ? "primary" : "secondary"))
        .lineLimit(1).truncation("middle").layoutPriority(1),
      Spacer({ minLength: 0 }),
    ])
      .paddingHorizontal(8).paddingVertical(2)
      .cornerRadius(6).hoverBackground("#7f7f7f24")
      .frame({ maxWidth: "infinity" }).cursor("pointer")
      .onTap(() => selectWorkspace(g().id)),
    HStack({ spacing: 0 }, [
      Rectangle().fill("clear").frame({ width: 11, height: 1 }),
      Rectangle().fill("#7f7f7f40").frame({ width: 1 }),
      VStack({ spacing: 1 }, [ForEach({ items: () => g().list, key: (e) => e.key }, (e) => agentRow(e, false))]),
    ]).frame({ maxWidth: "infinity" }),
  ]);
}

function symbolsOf(list) {
  const out = [];
  for (const st of ["needs_input", "working", "done", "idle"]) {
    const n = list.filter((e) => e.st === st).length;
    if (n) out.push({ k: st, text: SYM[st] + (n > 1 ? n : ""), color: SYM_COLOR[st] });
  }
  return out;
}

// per-space agent list open/closed (2026-11-30 형: survives sidebar reload / cmux restart, saved as ` ; folded: 1`
// inside the space's `models:` description; user-authored descriptions are folded in memory only).
function isFoldedFromDesc(w) {
  const d = String((w && w.description) || "");
  if (!d.startsWith("models:")) return false;
  return d.slice(7).split(" ; ").some((part) => part.trim() === "folded: 1");
}
function withFoldedInDesc(desc, folded) {
  const d = String(desc || "");
  if (d && !d.startsWith("models:")) return null;
  const parts = d.slice(7).split(" ; ").map((part) => part.trim()).filter((part) => part && !part.startsWith("folded:"));
  if (folded) parts.push("folded: 1");
  return parts.length ? "models: " + parts.join(" ; ") : "";
}
function _nowSec() {
  const e = epoch();
  return e > 0 ? e : Math.floor(Date.now() / 1000);
}
function _foldOverrideValue(entry) {
  return typeof entry === "object" && entry !== null ? !!entry.folded : !!entry;
}
function _foldOverrideExpired(entry, now) {
  if (typeof entry !== "object" || entry === null || !Number.isFinite(entry.ts) || entry.ts <= 0) return true;
  return now > 0 && (now - entry.ts) >= FOLD_OVERRIDE_GRACE_SECS;
}
function buildNextDescription(w, readKeys, forcedReadKey) {
  const raw = String((w && w.description) || "");
  if (raw && !raw.startsWith("models:")) return null;
  const folded = agentsFoldOverride.has(w.id) ? _foldOverrideValue(agentsFoldOverride.get(w.id)) : isFoldedFromDesc(w);
  let next = withFoldedInDesc(raw, folded);
  if (next === null) return null;
  if (raw.startsWith("models:")) {
    const tokens = pendingReadReplyTokens(next || raw, readKeys ?? readReplies());
    if (forcedReadKey) {
      const curKey = String(forcedReadKey).toLowerCase();
      if (!tokens.includes(curKey) && !String(next || "").toLowerCase().includes("read-reply: " + curKey)) {
        tokens.push(curKey);
      }
    }
    if (tokens.length) {
      const prefix = next && next.startsWith("models:") ? next : "models:";
      next = (prefix === "models:" ? "models: " : prefix + " ; ") + tokens.map((k) => "read-reply: " + k).join(" ; ");
    }
  }
  return next;
}
const agentsFoldOverride = new Map(); // workspace id -> { folded: bool, ts: sec }
const FOLD_OVERRIDE_GRACE_SECS = 15;
const [agentsTick, setAgentsTick] = signal(0);
const descSyncState = new Map(); // workspace id -> { lastHostDesc, lastSent, retries, lastAt }
const MAX_DESC_SYNC_RETRIES = 3;
const DESC_SYNC_DEBOUNCE_SECS = 5;

function _recordDescSyncSent(wsId, hostDesc, sentDesc) {
  if (!wsId) return;
  descSyncState.set(wsId, {
    lastHostDesc: String(hostDesc || ""),
    lastSent: String(sentDesc || ""),
    retries: 0,
    lastAt: _nowSec(),
  });
}

function reconcileWorkspaceDescriptions() {
  const wsList = data.workspaces() ?? [];
  const reads = readReplies();
  const now = _nowSec();
  let resent = 0;
  for (const w of wsList) {
    if (!w || !w.id) continue;
    const raw = String(w.description || "");
    if (raw && !raw.startsWith("models:")) {
      descSyncState.delete(w.id);
      continue;
    }
    const persistedFolded = isFoldedFromDesc(w);
    const hasFoldOv = agentsFoldOverride.has(w.id);
    const foldEntry = hasFoldOv ? agentsFoldOverride.get(w.id) : null;
    const ovFolded = hasFoldOv ? _foldOverrideValue(foldEntry) : persistedFolded;
    const foldMismatch = hasFoldOv && ovFolded !== persistedFolded;
    const pendingReads = raw.startsWith("models:") ? pendingReadReplyTokens(raw, reads) : [];
    const readMismatch = pendingReads.length > 0;
    if (!foldMismatch && !readMismatch) {
      // Keep recent fold intent through the grace window so a late Python write arriving
      // after the click's own host echo still gets reconciled back to the user's click.
      if (hasFoldOv && _foldOverrideExpired(foldEntry, now)) agentsFoldOverride.delete(w.id);
      descSyncState.delete(w.id);
      continue;
    }
    const nextDesc = buildNextDescription(w, reads, null);
    if (nextDesc === null || nextDesc === raw) continue;
    const prev = descSyncState.get(w.id);
    const hostChanged = !prev || prev.lastHostDesc !== raw;
    const debounced = prev && !hostChanged && (now <= 0 || prev.lastAt <= 0 || now - prev.lastAt < DESC_SYNC_DEBOUNCE_SECS);
    if (debounced) continue;
    const retries = prev ? prev.retries : 0;
    if (retries >= MAX_DESC_SYNC_RETRIES) continue;
    descSyncState.set(w.id, {
      lastHostDesc: raw,
      lastSent: nextDesc,
      retries: retries + 1,
      lastAt: now,
    });
    if (nextDesc) cmux("workspace.action", { action: "set_description", workspace_id: w.id, description: nextDesc });
    else cmux("workspace.action", { action: "clear_description", workspace_id: w.id });
    resent += 1;
  }
  return resent;
}

const descSyncWatcher = typeof computed === "function" ? computed(() => {
  data.workspaces();
  readReplies();
  agentsTick();
  epoch();
  return reconcileWorkspaceDescriptions();
}) : null;

function agentsOpen(w) {
  agentsTick();
  const ws = w && typeof w === "object" ? w : null;
  const id = ws ? ws.id : w;
  const persisted = isFoldedFromDesc(ws);
  if (agentsFoldOverride.has(id)) {
    const entry = agentsFoldOverride.get(id);
    const ov = _foldOverrideValue(entry);
    if (ws && ov === persisted && _foldOverrideExpired(entry, _nowSec())) agentsFoldOverride.delete(id);
    else return !ov;
  }
  return !persisted;
}
function toggleAgents(w) {
  if (!w || typeof w !== "object") return;
  const nextFolded = agentsOpen(w);
  agentsFoldOverride.set(w.id, { folded: nextFolded, ts: _nowSec() });
  const nextDesc = buildNextDescription(w, readReplies(), null);
  if (nextDesc !== null) {
    _recordDescSyncSent(w.id, String(w.description || ""), nextDesc);
    if (nextDesc) cmux("workspace.action", { action: "set_description", workspace_id: w.id, description: nextDesc });
    else cmux("workspace.action", { action: "clear_description", workspace_id: w.id });
  }
  setAgentsTick(agentsTick() + 1);
}

function agentRow(e, showWs) {
  const need = () => e().st === "needs_input";
  return HStack({ spacing: 7 }, [
    Text(() => SYM[e().st] ?? "○").font(11).monospaced().weight("bold")
      .color(() => SYM_COLOR[e().st] ?? "#6B6F79").frame({ width: 11 }),
    VStack({ spacing: 0 }, [
      Text(() => e().title).font(12).monospaced().weight("semibold")
        .color(() => (need() ? RED : "primary"))
        .lineLimit(1).truncation("middle"),
      HStack({ spacing: 0 }, [
        Text(() => e().model).font(10).monospaced().color(() => CO[e().co]).fixedSize(),
        Text(() => {
          const t = e().t ? fmt(epoch() - e().t) : "";
          const tail = showWs && e().remote ? " · " + displayTitle(e().ws) : "";
          return " · " + (WORD[e().st] ?? "") + (t ? " · " + t : "") + tail;
        }).font(10).monospaced().color("tertiary").lineLimit(1).truncation("tail"),
      ]),
    ]).layoutPriority(1),
    Spacer({ minLength: 0 }),
  ])
    .paddingHorizontal(6).paddingVertical(3)
    .cornerRadius(6)
    .background(() => (need() ? RED + "1a" : null))
    .hoverBackground("#7f7f7f24")
    .frame({ maxWidth: "infinity" })
    .cursor("pointer")
    .onTap(() => openAgentRow(e()));
}

const WORKSPACE_ROW_LEADING_INSET = 0;
const WORKSPACE_FOLDER_WIDTH = 12;
const WORKSPACE_FOLDER_HEIGHT = 12;

function workspaceFolderIcon(w, expanded) {
  const color = () => isSelected(w()) ? "#8BB4E3" : "tertiary";
  const scale = 0.8;
  const segment = (left, top, width, height, rotation = 0) =>
    ZStack([
      Rectangle().fill(color).frame({ width: width * scale, height: height * scale }),
    ]).rotation(rotation).paddingLeading(left * scale).paddingTop(top * scale);

  return ZStack([
    Image("folder").font(11).color(color).opacity(() => expanded() ? 0 : 1),
    ZStack({ alignment: "topLeading" }, [
      // Back panel: upright edge, tab, and top lip.
      segment(1, 2, 1, 9.5),
      segment(1, 2, 4.5, 1),
      segment(4.9, 2.8, 2.5, 1, 42),
      segment(6.7, 4, 5.2, 1),
      segment(11.4, 4, 1, 2.4),
      // Front panel: the two sides tilt forward.
      segment(3.9, 5.6, 10.2, 1),
      segment(1.3, 11, 10.2, 1),
      segment(2.3, 5.8, 1, 6, 26),
      segment(12.25, 5.8, 1, 6, 26),
    ]).frame({ width: 12, height: WORKSPACE_FOLDER_HEIGHT }).opacity(() => expanded() ? 1 : 0),
  ]).frame({ width: WORKSPACE_FOLDER_WIDTH, height: WORKSPACE_FOLDER_HEIGHT });
}

function workspacePrefix(w) {
  const hasAgents = () => agentsOf(w()).length > 0;
  const expanded = () => !!w() && hasAgents() && (agentsOpen(w()) || searching());
  const onDisclosureTap = (payload) => {
    const workspace = w();
    if (!workspace) return;
    if (hasAgents()) toggleAgents(workspace);
    else handleRowClick(workspace, payload);
  };
  return HStack({ spacing: 0 }, [
    Image("chevron.right").font(9).color("tertiary")
      .rotation(() => expanded() ? 90 : 0)
      .opacity(() => hasAgents() ? 1 : 0)
      .frame({ width: 14, height: 14 })
      .onTap(onDisclosureTap),
    Button(
      () => hasAgents() ? (expanded() ? "대화 목록 접기" : "대화 목록 펼치기") : "작업 공간 열기",
      onDisclosureTap,
      [ZStack([
        // A nearly transparent fill gives the plain button a hit area across the outline.
        Rectangle().fill("#FFFFFF03").frame({ width: WORKSPACE_FOLDER_WIDTH, height: 14 }),
        workspaceFolderIcon(w, expanded),
      ])],
    ),
  ]).paddingTrailing(5);
}

// The workspace's open agents sit under its row when its folder is expanded.
function agentsBlock(w, entry) {
  const items = () => {
    const ws = w();
    if (!ws || !(agentsOpen(ws) || searching())) return [];
    const q = qlow();
    let list = agentsOf(ws);
    if (q && !String(ws.title).toLowerCase().includes(q)) list = list.filter((e) => String(e.title).toLowerCase().includes(q));
    return list;
  };
  return HStack({ spacing: 0 }, [
    Rectangle().fill("clear").frame(() => ({ width: WORKSPACE_ROW_LEADING_INSET + WORKSPACE_FOLDER_WIDTH / 2 + (entry().groupId ? 28 : 14), height: 1 })),
    Rectangle().fill("#7f7f7f40").frame({ width: 1 }),
    VStack({ spacing: 1 }, [ForEach({ items, key: (e) => "in:" + e.key }, (e) => agentRow(e, false))]),
  ]).opacity(() => (items().length ? 1 : 0))
    .frame(() => ({ maxWidth: "infinity", maxHeight: items().length ? 10000 : 0 }));
}

'''

# 0) cancel any pending cross-workspace tab focus when the user selects another workspace
rep("""function selectWorkspace(id) {
  if (!id) return;
  selectOverride = id;
  setSelectTick(selectTick() + 1);
  cmux("workspace.select", { workspace_id: id });
}""", """function selectWorkspace(id) {
  if (!id) return;
  cancelPendingFocus(id);
  selectOverride = id;
  setSelectTick(selectTick() + 1);
  cmux("workspace.select", { workspace_id: id });
}""")

# 1) search filter inside the template's visible list (drag indexes stay consistent with what is shown)
rep("  ws = ws.filter((w) => !closedOverride.has(w.id));",
    "  ws = ws.filter((w) => !closedOverride.has(w.id));\n"
    "  const q = qlow();\n"
    "  if (q) ws = ws.filter((w) => String(w.title).toLowerCase().includes(q) ||\n"
    "    agentsOf(w).some((e) => String(e.title).toLowerCase().includes(q)));")

# 2) the workspace row: chevron for the agent list + status symbols, then the agents under it
rep("function workspaceRow(w, entry) {", "function workspaceRowCore(w, entry) {")
rep("""  return ZStack({ alignment: "trailing" }, [
    HStack({ spacing: 0 }, [
      Text(() => displayTitle(w()))
        .font(13)
        .lineLimit(1)
        .truncation("tail")
        .marquee()
        .color(() => (isSelected(w()) ? "primary" : "secondary")),
      Spacer({ minLength: 0 }),
    ])
      .frame({ maxWidth: "infinity" }),
    ZStack({}, [
      // Unread badge at rest; on hover it yields to the close button.
      Text(() => (w()?.unread > 0 ? String(w().unread) : ""))
        .font("caption2").bold().color("white")
        .paddingHorizontal(() => (w()?.unread > 0 ? 5 : 0))
        .paddingVertical(() => (w()?.unread > 0 ? 1 : 0))
        .background(() => (w()?.unread > 0 ? "#E4573D" : null))
        .cornerRadius(7)
        .hideOnHover(),
      // Pin marker shows when pinned and no unread badge claims the slot.
      Image("pin.fill")
        .font(8).color("tertiary")
        .opacity(() => (w()?.pinned && !(w()?.unread > 0) ? 1 : 0))
        .hideOnHover(),
      // Circular close: uniform padding around the glyph + full-round corner
      // (the background hugs content+padding, so padding IS the circle size).
      // The circle only paints while the X ITSELF is hovered (hoverBackground
      // with no resting background tracks the node's own pointer).
      Image("xmark")
        .font(9).weight("semibold").color("secondary")
        .padding(4)
        .cornerRadius(9)
        .hoverBackground("#7f7f7f4a")
        .showOnHover()
        .onTap(() => closeWorkspace(w().id)),
    ]),
  ])
""", """  // 2026-11-30 형: 긴 공간 이름 위에 오른쪽 상태 기호(◐, ○2)가 겹쳐 찍혀서, 평소 보이는 기호·안 읽음 배지·고정 핀은
  // 제목과 같은 줄 흐름(HStack)에 두고(fixedSize) 제목이 그 앞에서 말줄임되게 했어요. 호버 때는 이 묶음이 숨고
  // 닫기 버튼만 오른쪽 끝에 떠요(호버 중 긴 제목은 marquee로 흘러가요).
  return ZStack({ alignment: "trailing" }, [
    HStack({ spacing: 0 }, [
      workspacePrefix(w),
      Text(() => displayTitle(w()))
        .font(13)
        .lineLimit(1)
        .truncation("tail")
        .marquee()
        .color(() => (isSelected(w()) ? "primary" : "secondary")),
      Spacer({ minLength: 4 }),
      HStack({ spacing: 4 }, [
        ForEach({ items: () => symbolsOf(agentsOf(w())), key: (x) => x.k }, (x) =>
          Text(() => x().text).font(11).monospaced().weight("bold").color(() => x().color).fixedSize()),
        ZStack({}, [
          // Unread badge at rest; on hover it yields to the close button.
          Text(() => (w()?.unread > 0 ? String(w().unread) : ""))
            .font("caption2").bold().color("white")
            .paddingHorizontal(() => (w()?.unread > 0 ? 5 : 0))
            .paddingVertical(() => (w()?.unread > 0 ? 1 : 0))
            .background(() => (w()?.unread > 0 ? "#E4573D" : null))
            .cornerRadius(7)
            .hideOnHover(),
          // Pin marker shows when pinned and no unread badge claims the slot.
          Image("pin.fill")
            .font(8).color("tertiary")
            .opacity(() => (w()?.pinned && !(w()?.unread > 0) ? 1 : 0))
            .hideOnHover(),
        ]),
      ]).fixedSize().hideOnHover(),
    ])
      .frame({ maxWidth: "infinity" }),
    // Circular close: uniform padding around the glyph + full-round corner
    // (the background hugs content+padding, so padding IS the circle size).
    // The circle only paints while the X ITSELF is hovered (hoverBackground
    // with no resting background tracks the node's own pointer).
    Image("xmark")
      .font(9).weight("semibold").color("secondary")
      .padding(4)
      .cornerRadius(9)
      .hoverBackground("#7f7f7f4a")
      .showOnHover()
      .onTap(() => closeWorkspace(w().id)),
  ])
""")
rep("""    .paddingHorizontal(10)
    .paddingVertical(6)
    .marginLeading(() => (entry().groupId ? 14 : 0))""", """    .paddingLeading(WORKSPACE_ROW_LEADING_INSET)
    .paddingTrailing(7)
    .paddingVertical(5)
    .marginLeading(() => (entry().groupId ? 14 : 0))""")
rep("""    .paddingHorizontal(10)
    .paddingVertical(6)
    .cornerRadius(8)
    .background("#7f7f7f3d")
    .marginLeading""", """    .paddingLeading(WORKSPACE_ROW_LEADING_INSET)
    .paddingTrailing(7)
    .paddingVertical(5)
    .cornerRadius(8)
    .background("#7f7f7f3d")
    .marginLeading""")
rep("""function workspaceEditRow(w, entry) {
  return HStack({ spacing: 8 }, [
    TextField""", """function workspaceEditRow(w, entry) {
  return HStack({ spacing: 0 }, [
    workspacePrefix(w),
    TextField""")
rep("// In-place editor row (same box as a workspace row).", """function workspaceRow(w, entry) {
  return VStack({ spacing: 1 }, [workspaceRowCore(w, entry), agentsBlock(w, entry)]);
}

// In-place editor row (same box as a workspace row).""")

# 2b) Pure folder-style workspace groups: show ALL member workspaces (including anchor) under the group header,
# auto-expand matching groups while searching, click header to fold/unfold, and safely transfer/ungroup anchors
# whenever a workspace is dragged or removed from a group.
rep("""// The anchor workspace IS the header (matching the built-in sidebar).
const memberRowsOf = (id) => {
  const g = groupById(id);
  return membersOf(id).filter((w) => !g || w.id !== g.anchorId);
};""", """// Pure folder-style group: every member workspace (including anchor) appears below the group header.
const memberRowsOf = (id) => membersOf(id);

function releaseGroupAnchors(movingIds, targetGroupId) {
  const allWs = (data.workspaces() ?? []).filter((w) => !closedOverride.has(w.id));
  const movingSet = new Set(movingIds);
  const dissolved = new Set();
  for (const g of data.groups() ?? []) {
    if (g.id === targetGroupId) continue;
    if (!movingSet.has(g.anchorId)) continue;
    const staying = allWs.find((w) => w.group === g.id && !movingSet.has(w.id));
    if (staying) {
      cmux("workspace.group.set_anchor", { group_id: g.id, workspace_id: staying.id });
    } else {
      cmux("workspace.group.ungroup", { group_id: g.id });
      dissolved.add(g.id);
    }
  }
  return dissolved;
}

function moveWorkspacesToGroup(movingIds, targetGroupId) {
  const allWs = (data.workspaces() ?? []).filter((w) => !closedOverride.has(w.id));
  const dissolved = releaseGroupAnchors(movingIds, targetGroupId);
  for (const rid of movingIds) {
    const row = allWs.find((w) => w.id === rid);
    if (!row || (row.group ?? null) === targetGroupId) continue;
    if (targetGroupId) {
      cmux("workspace.group.add", { group_id: targetGroupId, workspace_id: rid });
    } else if (!dissolved.has(row.group)) {
      cmux("workspace.group.remove", { workspace_id: rid });
    }
  }
}""")

rep("""    if (!isCollapsed(g)) {
      for (const m of memberRowsOf(g.id)) out.push(wsEntry(m, g.id));
    }""", """    if (!isCollapsed(g) || searching()) {
      for (const m of memberRowsOf(g.id)) out.push(wsEntry(m, g.id));
    }""")

rep("""  for (const rid of movingIds) {
    const row = ws.find((w) => w.id === rid);
    if (!row) continue;
    if ((row.group ?? null) !== container) {
      if (container) {
        cmux("workspace.group.add", { group_id: container, workspace_id: rid });
      } else {
        cmux("workspace.group.remove", { workspace_id: rid });
      }
    }
  }""", """  moveWorkspacesToGroup(movingIds, container);""")

rep("""  const groupItems = (data.groups() ?? []).map((g) =>
    Button(() => (groupById(g.id)?.name ?? ""), () => {
      for (const id of bulkIds(w())) cmux("workspace.group.add", { group_id: g.id, workspace_id: id });
      clearMultiSelect();
    }));
  const count = () => bulkIds(w()).length;
  return [
    Button(() => (count() > 1 ? "New Group from " + count() + " Workspaces" : "New Group with This"), () => {
      cmux("workspace.group.create", {
        name: "New Group",
        child_workspace_ids: JSON.stringify(bulkIds(w())),
      });
      clearMultiSelect();
    }),""", """  const groupItems = (data.groups() ?? []).map((g) =>
    Button(() => (groupById(g.id)?.name ?? ""), () => {
      moveWorkspacesToGroup(bulkIds(w()), g.id);
      clearMultiSelect();
    }));
  const count = () => bulkIds(w()).length;
  return [
    Button(() => (count() > 1 ? count() + "개로 새 그룹 만들기" : "이 공간으로 새 그룹 만들기"), () => {
      const ids = bulkIds(w());
      releaseGroupAnchors(ids, null);
      cmux("workspace.group.create", {
        name: "새 그룹",
        child_workspace_ids: JSON.stringify(ids),
      });
      clearMultiSelect();
    }),""")

rep("""    Button("Remove from Group", () => cmux("workspace.group.remove", { workspace_id: w().id })),""",
    """    Button("그룹에서 빼기", () => {
      moveWorkspacesToGroup(bulkIds(w()), null);
      clearMultiSelect();
    }),""")

rep("""function groupHeader(groupId) {
  const g = () => groupById(groupId) ?? { id: groupId, name: "", collapsed: false, pinned: false };
  const anchor = () => (data.workspaces() ?? []).find((w) => w.id === g().anchorId);
  const groupAct = (action) => () =>
    cmux("workspace.group.action", { group_id: groupId, action });
  return HStack({ spacing: 6 }, [
    // The chevron toggles collapse; clicking anywhere else selects the
    // group's anchor workspace (built-in sidebar behavior). Chevron only,
    // no folder icon. One glyph that ROTATES (right -> down on expand):
    // rotation animates as one motion with the accordion, and the fixed box
    // keeps the header height constant.
    Image("chevron.right")
      .font(10).weight("semibold").color("tertiary")
      .rotation(() => (isCollapsed(g()) ? 0 : 90))
      .frame({ width: 14, height: 16 })
      .onTap(() => toggleCollapse(g())),
    Text(() => g().name).font(12).weight("semibold").lineLimit(1).truncation("tail")
      .color(() => (isSelected(anchor()) ? "primary" : "secondary")),
    Spacer(),
  ])
    .paddingLeading(8)
    .paddingTrailing(10)
    .paddingVertical(5)
    .cornerRadius(8)
    .background(() => (isSelected(anchor()) ? "#7f7f7f3d" : null))
    .hoverBackground(() => (isSelected(anchor()) ? "#7f7f7f3d" : "#7f7f7f1c"))
    .frame({ maxWidth: "infinity" })
    .fixed()
    .block("h:" + groupId)
    .onTap(() => selectWorkspace(anchor()?.id))
    .onDoubleTap(() => setEditingId("h:" + groupId))
    .contextMenu([
      Button("Rename Group", () => setEditingId("h:" + groupId)),
      Button(() => (isCollapsed(g()) ? "Expand" : "Collapse"), () => toggleCollapse(g())),
      Button(() => (g().pinned ? "Unpin Group" : "Pin Group"), () =>
        cmux("workspace.group.action", { group_id: groupId, action: g().pinned ? "unpin" : "pin" })),
      Divider(),
      Button("Ungroup", groupAct("ungroup")),
      Button("Delete Group", groupAct("delete")).destructive(),
    ]);
}""", """function groupHeader(groupId) {
  const g = () => groupById(groupId) ?? { id: groupId, name: "", collapsed: false, pinned: false };
  const groupMembers = () => membersOf(groupId);
  const groupAgents = () => groupMembers().flatMap(agentsOf);
  const collapsed = () => !searching() && isCollapsed(g());
  const hasSelectedInside = () => collapsed() && groupMembers().some(isSelected);
  const groupAct = (action) => () =>
    cmux("workspace.group." + action, { group_id: groupId });
  return HStack({ spacing: 6 }, [
    Image("chevron.right")
      .font(10).weight("semibold").color("tertiary")
      .rotation(() => (collapsed() ? 0 : 90))
      .frame({ width: 14, height: 16 }),
    Text(() => g().name).font(12).weight("semibold").lineLimit(1).truncation("tail")
      .color(() => (hasSelectedInside() ? "primary" : "secondary")),
    Spacer({ minLength: 4 }),
    HStack({ spacing: 4 }, [
      ForEach({ items: () => (collapsed() ? symbolsOf(groupAgents()) : []), key: (x) => "gs:" + x.k }, (x) =>
        Text(() => x().text).font(11).monospaced().weight("bold").color(() => x().color).fixedSize()),
      Text(() => String(groupMembers().length))
        .font(10).monospaced().color("tertiary").fixedSize(),
    ]).fixedSize(),
  ])
    .paddingLeading(8)
    .paddingTrailing(10)
    .paddingVertical(5)
    .cornerRadius(8)
    .background(() => (hasSelectedInside() ? "#7f7f7f3d" : null))
    .hoverBackground(() => (hasSelectedInside() ? "#7f7f7f3d" : "#7f7f7f1c"))
    .frame({ maxWidth: "infinity" })
    .fixed()
    .block("h:" + groupId)
    .onTap(() => toggleCollapse(g()))
    .onDoubleTap(() => setEditingId("h:" + groupId))
    .contextMenu([
      Button("그룹 이름 바꾸기", () => setEditingId("h:" + groupId)),
      Button(() => (isCollapsed(g()) ? "펼치기" : "접기"), () => toggleCollapse(g())),
      Button(() => (g().pinned ? "그룹 고정 풀기" : "그룹 맨 위에 고정"), () =>
        cmux(g().pinned ? "workspace.group.unpin" : "workspace.group.pin", { group_id: groupId })),
      Divider(),
      Button("그룹 풀기", groupAct("ungroup")),
      Button("그룹 지우기", groupAct("delete")).destructive(),
    ]);
}""")

# 3) Korean menu labels
for old, new in [
    ('Button("Rename", () => setEditingId(w().id)),', 'Button("이름 바꾸기", () => setEditingId(w().id)),\n    Button("원래 이름으로", act("clear_name")),'),
    ('(w()?.pinned ? "Unpin" : "Pin")', '(w()?.pinned ? "고정 풀기" : "맨 위에 고정")'),
    ('(w()?.unread > 0 ? "Mark as Read" : "Mark as Unread")', '(w()?.unread > 0 ? "읽음으로 표시" : "안 읽음으로 표시")'),
    ('Menu("Move", [', 'Menu("옮기기", ['),
    ('Button("Move Up", act("move_up")),', 'Button("한 칸 위로", act("move_up")),'),
    ('Button("Move Down", act("move_down")),', 'Button("한 칸 아래로", act("move_down")),'),
    ('Button("Move to Top", act("move_top")),', 'Button("맨 위로", act("move_top")),'),
    ('Menu("Move to Group", groupItems),', 'Menu("그룹에 넣기", groupItems),'),
    ('Button("Close Others", act("close_others")).destructive(),', 'Button("다른 공간 모두 닫기", act("close_others")).destructive(),'),
    ('(count() > 1 ? "Close " + count() + " Workspaces" : "Close")', '(count() > 1 ? count() + "개 공간 닫기" : "공간 닫기")'),
    ('placeholder: "Workspace name",', 'placeholder: "공간 이름",'),
    ('placeholder: "Group name",', 'placeholder: "그룹 이름",'),
]:
    rep(old, new)

# 4) root: search + working + single-line spaces + bottom agents for the selected workspace
rep("""sidebar(() =>
  VStack({ spacing: 4 }, [
  Reorderable(""", """function projectKeyOf(w) {
  const raw = String((w && w.directory) || "").trim().replace(/\/+$/, "");
  if (!raw || raw === "/" || raw === "~" || /^\/Users\/[^/]+$/.test(raw)) return "";
  return raw;
}

function selectedWorkspace() {
  selectTick();
  closeTick();
  if (pendingFocusWatcher) pendingFocusWatcher();
  if (descSyncWatcher) descSyncWatcher();
  const all = (data.workspaces() ?? []).filter((w) => !closedOverride.has(w.id));
  const hostSelected = data.selectedId();
  if (selectOverride && hostSelected === selectOverride) selectOverride = null;
  const targetId = selectOverride || hostSelected;
  return all.find((w) => w.id === targetId) ?? all.find((w) => w.selected) ?? null;
}

function selectedProjectSpaces() {
  const ws = selectedWorkspace();
  if (!ws) return { ws: null, projKey: "", spaces: [] };
  const projKey = projectKeyOf(ws);
  if (!projKey) return { ws, projKey: "", spaces: [ws] };
  const all = (data.workspaces() ?? []).filter((w) => !closedOverride.has(w.id));
  const matched = all.filter((w) => projectKeyOf(w) === projKey);
  return { ws, projKey, spaces: matched.length ? matched : [ws] };
}

function selectedAgentsHeaderLabel() {
  const { ws, projKey, spaces } = selectedProjectSpaces();
  if (!ws) return "";
  if (projKey && spaces.length > 1) {
    const base = projKey.split("/").pop() || displayTitle(ws);
    return "· " + base;
  }
  return "· " + displayTitle(ws);
}

const selectedAgents = computed(() => {
  const { ws, projKey, spaces } = selectedProjectSpaces();
  if (!ws) return [];
  const q = qlow();
  const projName = projKey ? (projKey.split("/").pop() || "").toLowerCase() : "";
  const projMatched = q && projName && projName.includes(q);
  const out = [];
  for (const sp of spaces) {
    const remote = sp.id !== ws.id;
    const spMatched = q && String(sp.title || "").toLowerCase().includes(q);
    for (const item of agentsOf(sp)) {
      if (q && !projMatched && !spMatched && !String(item.title || "").toLowerCase().includes(q)) continue;
      out.push(remote ? { ...item, remote: true } : item);
    }
  }
  out.sort((x, y) => (RANK[x.st] ?? 4) - (RANK[y.st] ?? 4)
    || ((x.remote ? 1 : 0) - (y.remote ? 1 : 0))
    || (y.t - x.t));
  return out;
});

sidebar(() =>
  VStack({ spacing: 4 }, [
  HStack({ spacing: 6 }, [
    Text("⌕").font(12).color("tertiary"),
    TextField(() => query(), { placeholder: "공간이나 탭 이름", onEdit: (t) => setQuery(t), autofocus: false })
      .font(12).monospaced(),
  ])
    .paddingHorizontal(8).paddingVertical(6)
    .background("#00000033").cornerRadius(8)
    .borderColor("#7f7f7f40").borderWidth(1),
  HStack({ spacing: 6 }, [
    Text("working").font(11).monospaced().color("secondary"),
    Spacer(),
    Text(() => (active().length ? String(active().length) : "—")).font(10).monospaced().color("tertiary"),
  ]).paddingHorizontal(8).paddingVertical(2),
  ForEach({ items: activeGroups, key: (g) => "actg:" + g.id }, (g) => activeGroupBlock(g)),
  Divider().paddingVertical(4),
  HStack({ spacing: 6 }, [
    Text("spaces").font(11).monospaced().color("secondary"),
    Spacer(),
    Text(() => String(visibleWorkspaces().length) + "개").font(10).monospaced().color("tertiary")
      .lineLimit(1).fixedSize(),
  ]).paddingHorizontal(8).paddingVertical(2),
  Reorderable(""")

rep("""      const w = () => (data.workspaces() ?? []).find((x) => x.id === entry.wsId);
      return entry.editing ? workspaceEditRow(w, e) : workspaceRow(w, e);
    }
  ),
  ]),
  { surface: "glass" }
)""", """      const w = () => (data.workspaces() ?? []).find((x) => x.id === entry.wsId);
      return entry.editing ? workspaceEditRow(w, e) : workspaceRow(w, e);
    }
  ),
  Divider().paddingVertical(4),
  HStack({ spacing: 4 }, [
    Text("agents").font(11).monospaced().color("secondary").fixedSize(),
    Text(() => selectedAgentsHeaderLabel())
      .font(11).monospaced().weight("semibold").color("#8BB4E3").lineLimit(1).truncation("tail"),
    Spacer({ minLength: 4 }),
    Text(() => (selectedAgents().length ? String(selectedAgents().length) + "개" : "—"))
      .font(10).monospaced().color("tertiary").lineLimit(1).fixedSize(),
  ]).paddingHorizontal(8).paddingVertical(2),
  VStack({ spacing: 1 }, [
    ForEach({ items: selectedAgents, key: (e) => "sel:" + e.key }, (e) => agentRow(e, true)),
  ]),
  HStack({ spacing: 0 }, [
    Text(() => (selectedWorkspace() ? (selectedAgents().length ? "" : "열린 에이전트 없음") : "선택된 공간 없음"))
      .font(11).monospaced().color("tertiary"),
    Spacer({ minLength: 0 }),
  ])
    .paddingHorizontal(8)
    .paddingVertical(() => (selectedAgents().length ? 0 : 4))
    .opacity(() => (selectedAgents().length ? 0 : 1))
    .frame(() => ({ maxWidth: "infinity", maxHeight: selectedAgents().length ? 0 : 28 })),
  ]),
  { surface: "glass" }
)""")

# put our header after the template's own top comment block
idx = s.index('// --- optimistic UI')
s = s[:idx] + HEADER + s[idx:]
open(out_path, 'w', encoding='utf-8').write(s)
print('built', out_path, len(s.splitlines()), 'lines')
