// The room only receives controls. Bus data never leaves this page.
export function joinRoom(controls, onState, status) {
  const url = new URLSearchParams(location.search).get('server');
  if (!url) return false;
  const server = new URL(url);
  if (server.origin !== 'ws://127.0.0.1:9941') throw Error('Local room only');
  const socket = new WebSocket(server);
  let slot = -1, timer;
  socket.onopen = () => socket.send(JSON.stringify({ type: 'hello' }));
  socket.onmessage = ({ data }) => {
    const msg = JSON.parse(data);
    if (msg.type === 'welcome') {
      slot = msg.slot;
      timer = setInterval(() => {
        if (socket.readyState === 1 && !socket.bufferedAmount)
          socket.send(JSON.stringify({ type: 'input', ...controls }));
      }, 1000 / 30);
    }
    if (msg.type === 'state' && slot >= 0) {
      const result = msg.result;
      const phase = result ? (result.winner == null ? 'No winner' : 'P' + (result.winner + 1) + ' wins') : msg.phase;
      const label = 'P' + (slot + 1) + ' · ' + phase;
      if (status.textContent !== label) status.textContent = label;
      onState(msg, slot);
    }
  };
  socket.onclose = ({ reason }) => {
    clearInterval(timer);
    status.textContent = reason || 'Room disconnected';
  };
  return true;
}
