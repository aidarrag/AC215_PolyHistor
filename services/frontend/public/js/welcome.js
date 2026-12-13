// The page before the first brief: black, with a faint field of grey nodes drifting and linking behind a centred
// brief box (css: .app.welcome). Drawn on a canvas, only while the welcome is showing; still when the viewer asked
// for reduced motion. Owner: Alex.
export class WelcomeBackground {
  constructor(canvas) {
    this.canvas = canvas; this.ctx = canvas.getContext("2d"); this.frame = null; this.points = [];
    this.still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.onResize = () => { this.size(); if (this.still) this.draw(); };
  }

  size() {
    const dpr = Math.min(2, window.devicePixelRatio || 1), w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    this.canvas.width = Math.round(w * dpr); this.canvas.height = Math.round(h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0); this.w = w; this.h = h;
    const n = Math.round((w * h) / 16000);   // about 90 points on a laptop screen
    while (this.points.length < n) this.points.push({ x: Math.random() * w, y: Math.random() * h, vx: (Math.random() - 0.5) * 0.12, vy: (Math.random() - 0.5) * 0.12, r: 1.2 + Math.random() * 2.2 });
    this.points.length = n;
  }

  start() {
    if (this.frame !== null) return;
    this.size(); window.addEventListener("resize", this.onResize);
    const tick = () => { this.step(); this.draw(); this.frame = this.still ? null : requestAnimationFrame(tick); };
    this.frame = requestAnimationFrame(tick);
  }

  stop() {
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.frame = null; window.removeEventListener("resize", this.onResize);
  }

  step() {
    const { w, h } = this;
    for (const p of this.points) {
      p.x += p.vx; p.y += p.vy;
      if (p.x < -10) p.x = w + 10; else if (p.x > w + 10) p.x = -10;
      if (p.y < -10) p.y = h + 10; else if (p.y > h + 10) p.y = -10;
    }
  }

  draw() {
    const { ctx, w, h, points } = this, reach = 130;
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 1;
    for (let i = 0; i < points.length; i++) {
      for (let j = i + 1; j < points.length; j++) {
        const a = points[i], b = points[j], d = Math.hypot(a.x - b.x, a.y - b.y);
        if (d > reach) continue;
        ctx.strokeStyle = `rgba(160, 165, 160, ${0.22 * (1 - d / reach)})`;
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      }
    }
    for (const p of points) {
      ctx.fillStyle = "rgba(170, 175, 170, 0.55)";
      ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
    }
  }
}
