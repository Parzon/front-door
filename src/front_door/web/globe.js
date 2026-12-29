// The globe of the app, small and drawn without a graphics card. Its colour is the state.

const POINTS = 420;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const COLORS = { ready: [79, 216, 238], working: [238, 123, 240], wrong: [255, 176, 46], fine: [69, 224, 106] };

export function globe(canvas) {
  const draw = canvas.getContext("2d");
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  let look = "ready";
  let color = [...COLORS.ready];
  let turn = 0;
  let before = 0;

  const frame = (now) => {
    const seconds = Math.min(0.1, (now - before) / 1000);
    before = now;
    turn += seconds * (calm.matches ? 0 : look === "working" ? 1.4 : 0.25);
    color = color.map((part, i) => part + (COLORS[look][i] - part) * Math.min(1, seconds * 6));
    const middle = canvas.width / 2;
    draw.clearRect(0, 0, canvas.width, canvas.height);
    draw.fillStyle = `rgb(${color.map(Math.round).join(" ")})`;
    for (let i = 0; i < POINTS; i += 1) {
      const y = 1 - ((i + 0.5) / POINTS) * 2;
      const ring = Math.sqrt(1 - y * y);
      const x = Math.cos(GOLDEN * i + turn) * ring;
      const z = Math.sin(GOLDEN * i + turn) * ring;
      draw.globalAlpha = 0.12 + 0.88 * ((z + 1) / 2) ** 2;
      const size = 1.2 + (z + 1);
      draw.fillRect(middle + x * middle * 0.9, middle + (y * 0.94 - z * 0.34) * middle * 0.86, size, size);
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  return { show: (next) => { look = next; } };
}
