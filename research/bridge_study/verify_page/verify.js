// Trang xác minh THỬ NGHIỆM — phát token GIẢ khi người dùng bấm xác nhận.
// KHÔNG dùng reCAPTCHA, KHÔNG liên quan Google. Token tự ký HMAC-SHA256 bằng khóa demo,
// khớp với issuer.py để bridge Python kiểm tra được.

const ISSUER_SECRET = 'demo-issuer-secret-not-a-real-key';

function b64url(bytes) {
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

async function hmacB64(secret, message) {
  const key = await crypto.subtle.importKey(
    'raw', new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' }, false, ['sign'],
  );
  const sig = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(message));
  return b64url(new Uint8Array(sig));
}

async function issueToken(requestId, action, ttlSec = 30) {
  const now = Date.now() / 1000;
  const payload = {
    rid: requestId, action,
    iat: Math.round(now * 1000) / 1000,
    exp: Math.round((now + ttlSec) * 1000) / 1000,
    nonce: b64url(crypto.getRandomValues(new Uint8Array(8))).slice(0, 16),
  };
  const body = b64url(new TextEncoder().encode(JSON.stringify(payload)));
  const sig = await hmacB64(ISSUER_SECRET, body);
  return `${body}.${sig}`;
}

// Extension (hoặc test) đặt yêu cầu vào đây; người dùng bấm nút để phát token.
let pendingRequest = null;
window.__studyVerify = {
  setRequest(req) {
    pendingRequest = req;
    document.getElementById('pending').textContent = req ? `${req.id} · ${req.action}` : 'chưa có';
  },
  lastToken: null,
  async confirm() {
    if (!pendingRequest) return null;
    const token = await issueToken(pendingRequest.id, pendingRequest.action);
    // Extension đọc lastToken để lấy kết quả sau khi NGƯỜI DÙNG bấm xác nhận.
    window.__studyVerify.lastToken = { id: pendingRequest.id, token };
    document.getElementById('last').textContent = token.slice(0, 24) + '…';
    return token;
  },
};

document.getElementById('confirm').addEventListener('click', async () => {
  if (!pendingRequest) {
    // Khi chạy tay không có extension: tự tạo một yêu cầu demo để thấy token.
    window.__studyVerify.setRequest({ id: 'demo-' + Date.now(), action: 'IMAGE_GENERATION' });
  }
  await window.__studyVerify.confirm();
});
