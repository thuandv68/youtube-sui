// Study Verify Bridge (MOCK) — service worker.
// Nối tới app Python qua ws://127.0.0.1:17800, nhận verify_request, đặt yêu cầu vào
// trang thử nghiệm localhost, chờ NGƯỜI DÙNG bấm xác nhận, rồi trả token GIẢ về app.
// KHÔNG dùng grecaptcha, KHÔNG truy cập Google/Flow. Chỉ chạy trên tab localhost.

const WS_URL = 'ws://127.0.0.1:17800';
const PAGE_HOSTS = new Set(['127.0.0.1', 'localhost']);
const RECONNECT_MS = 3000;
const POLL_MS = 400;
const CONFIRM_TIMEOUT_MS = 60000;

let ws = null;

function connect() {
  try { ws = new WebSocket(WS_URL); } catch (e) { setTimeout(connect, RECONNECT_MS); return; }
  ws.onopen = () => ws.send(JSON.stringify({ type: 'hello', client: 'study-extension', version: '0.1.0' }));
  ws.onclose = () => { ws = null; setTimeout(connect, RECONNECT_MS); };
  ws.onmessage = async (ev) => {
    let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.type === 'verify_request') {
      try {
        const token = await waitForUserToken(msg.id, msg.action);
        ws.send(JSON.stringify({ type: 'verify_response', id: msg.id, token }));
      } catch (e) {
        ws.send(JSON.stringify({ type: 'verify_response', id: msg.id, error: (e && e.message) || String(e) }));
      }
    }
  };
}

async function findPageTab() {
  const tabs = await chrome.tabs.query({});
  return tabs.find(t => {
    try { return PAGE_HOSTS.has(new URL(t.url || '').hostname); } catch (e) { return false; }
  });
}

// Đặt yêu cầu vào trang, rồi poll cho tới khi người dùng bấm xác nhận (page tự phát token giả).
async function waitForUserToken(id, action) {
  const tab = await findPageTab();
  if (!tab) throw new Error('Chưa mở trang thử nghiệm localhost');
  await chrome.scripting.executeScript({
    target: { tabId: tab.id }, world: 'MAIN',
    func: (req) => window.__studyVerify && window.__studyVerify.setRequest(req),
    args: [{ id, action }],
  });
  const deadline = Date.now() + CONFIRM_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, world: 'MAIN',
      func: (wantId) => {
        const t = window.__studyVerify && window.__studyVerify.lastToken;
        return t && t.id === wantId ? t.token : null;
      },
      args: [id],
    });
    if (res && res.result) return res.result;
    await new Promise(r => setTimeout(r, POLL_MS));
  }
  throw new Error('Người dùng chưa xác nhận (hết thời gian)');
}

connect();
chrome.runtime.onInstalled.addListener(connect);
