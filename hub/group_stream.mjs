// 标准输入的首行是一次性票据，其余行是 Python 持久化后给出的钉钉协议回执。
import { createInterface } from 'node:readline';

const input = createInterface({input: process.stdin, crlfDelay: Infinity});
const maxBytes = 1024 * 1024;
let socket;
let timer;

function finish(code = 0) {
  clearTimeout(timer);
  process.exit(code);
}

function deadline(ms) {
  clearTimeout(timer);
  timer = setTimeout(() => finish(1), ms);
}

function write(value) {
  if (process.stdout.writableLength > maxBytes) finish(1);
  process.stdout.write(JSON.stringify(value) + '\n');
}

input.on('line', line => {
  try {
    if (!socket) {
      const config = JSON.parse(line);
      const url = new URL(config.endpoint);
      url.searchParams.set('ticket', config.ticket);
      socket = new WebSocket(url);
      socket.addEventListener('open', () => {
        deadline(15 * 60_000);
        write('READY');
      });
      socket.addEventListener('message', event => {
        if (typeof event.data !== 'string' || Buffer.byteLength(event.data) > maxBytes) finish(1);
        try {
          const frame = JSON.parse(event.data);
          deadline(15 * 60_000);
          if (frame.type === 'SYSTEM' && frame.headers?.topic === 'disconnect') finish();
          if (frame && typeof frame === 'object' && !Array.isArray(frame)) write(frame);
        } catch { finish(1); }
      });
      socket.addEventListener('close', () => finish());
      socket.addEventListener('error', () => finish(1));
    } else if (socket.readyState === WebSocket.OPEN) {
      socket.send(line);
    }
  } catch { finish(1); }
});

deadline(20_000);
input.on('close', () => finish());
process.stdin.on('error', () => finish(1));
process.stdout.on('error', () => finish(1));
