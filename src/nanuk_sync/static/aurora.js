// The sky behind the page: a slow aurora, drawn very small and enlarged by the browser.
// The enlargement blurs it for free, so that it costs almost nothing, even without a
// graphics card. It holds no information: the page is complete without it.

const W = 160, H = 90;
const FRAME = 1000 / 24;
const DARK = {
  sky: [[5, 9, 18], [9, 17, 32]],
  curtains: [
    { low: [40, 226, 150], high: [70, 90, 235], at: 0.36, tall: 0.34, gain: 0.62, speed: 1, seed: 0 },
    { low: [40, 190, 220], high: [130, 70, 230], at: 0.22, tall: 0.28, gain: 0.46, speed: -0.7, seed: 40 },
    { low: [90, 240, 190], high: [60, 130, 240], at: 0.5, tall: 0.3, gain: 0.26, speed: 0.5, seed: 90 },
  ],
};
const LIGHT = {
  sky: [[222, 235, 246], [240, 245, 249]],
  curtains: [
    { low: [150, 232, 208], high: [178, 190, 250], at: 0.36, tall: 0.36, gain: 0.75, speed: 1, seed: 0 },
    { low: [160, 218, 244], high: [214, 190, 250], at: 0.22, tall: 0.3, gain: 0.6, speed: -0.7, seed: 40 },
    { low: [190, 244, 222], high: [180, 212, 250], at: 0.5, tall: 0.3, gain: 0.4, speed: 0.5, seed: 90 },
  ],
};

// Sums of sines whose periods never meet again: smooth, endless and without a table.
const wave = (x, t, seed) =>
  Math.sin(x * 3.1 + t * 0.21 + seed) * 0.5 + Math.sin(x * 6.7 - t * 0.13 + seed * 1.7) * 0.3 + Math.sin(x * 12.3 + t * 0.34 + seed * 0.6) * 0.14;
const rays = (x, t, seed) =>
  0.62 + 0.24 * Math.sin(x * 23 + t * 0.5 + seed) * Math.sin(x * 9 - t * 0.23) + 0.14 * Math.sin(x * 47 - t * 0.8 + seed * 2);

/** Start the sky on a canvas. Returns {animate(on), energy(value)}: energy is 0 at rest, 1 during a copy. */
export function aurora(canvas) {
  canvas.width = W;
  canvas.height = H;
  const pen = canvas.getContext("2d", { alpha: false });
  const image = pen.createImageData(W, H);
  const dark = matchMedia("(prefers-color-scheme: dark)"), calm = matchMedia("(prefers-reduced-motion: reduce)");
  let moving = true, wanted = 0, energy = 0, clock = 30, before = 0, waiting = 0;

  function draw() {
    const { sky, curtains } = dark.matches ? DARK : LIGHT;
    const pixels = image.data;
    // What depends on the column only is computed once per column.
    const columns = curtains.map(c => {
      const t = clock * c.speed;
      return Array.from({ length: W }, (_, i) => {
        const x = i / W;
        const presence = Math.max(0, 0.6 + 0.55 * Math.sin(x * 4.3 + t * 0.09 + c.seed));
        return { foot: c.at + 0.11 * wave(x, t, c.seed), gain: c.gain * (1 + energy * 0.7) * presence * rays(x, t, c.seed) };
      });
    });
    for (let j = 0, p = 0; j < H; j++) {
      const y = j / H;
      for (let i = 0; i < W; i++, p += 4) {
        let r = sky[0][0] + (sky[1][0] - sky[0][0]) * y, g = sky[0][1] + (sky[1][1] - sky[0][1]) * y, b = sky[0][2] + (sky[1][2] - sky[0][2]) * y;
        for (let k = 0; k < curtains.length; k++) {
          const c = curtains[k], { foot, gain } = columns[k][i], up = foot - y;
          // A curtain has a sharp foot and fades slowly towards the top.
          const shape = up > 0 ? Math.exp(-up / c.tall * 2.6) : Math.exp(up * 26);
          const a = Math.min(1, gain * shape), m = Math.min(1, Math.max(0, up / c.tall));
          r += (c.low[0] + (c.high[0] - c.low[0]) * m - r) * a;
          g += (c.low[1] + (c.high[1] - c.low[1]) * m - g) * a;
          b += (c.low[2] + (c.high[2] - c.low[2]) * m - b) * a;
        }
        pixels[p] = r; pixels[p + 1] = g; pixels[p + 2] = b; pixels[p + 3] = 255;
      }
    }
    pen.putImageData(image, 0, 0);
  }

  function step(now) {
    waiting = requestAnimationFrame(step);
    if (now - before < FRAME) return;
    const seconds = Math.min(0.1, (now - before) / 1000);
    before = now;
    energy += (wanted - energy) * Math.min(1, seconds * 1.5);
    clock += seconds * (1 + energy * 3);
    draw();
  }
  function settle() {
    cancelAnimationFrame(waiting);
    waiting = 0;
    draw();
    if (moving && !calm.matches && !document.hidden) waiting = requestAnimationFrame(step);
  }
  dark.addEventListener("change", settle);
  calm.addEventListener("change", settle);
  document.addEventListener("visibilitychange", settle);
  settle();
  return {
    animate(on) { moving = on; settle(); },
    energy(value) { wanted = value; },
  };
}
