const canvas = document.getElementById('workspace-rings');
const workspace = document.getElementById('workspace');
const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
const context = canvas.getContext('2d');

if (context) {
  const ringCount = 7;
  const particlesPerRing = 1700;
  const step = (2 * Math.PI) / particlesPerRing;
  const palette = ['#7193cc', '#6499ea', '#8dc8fa', '#c3e7ff', '#ecf7ff'];
  const particles = Array.from({ length: ringCount }, (_, ring) =>
    Array.from({ length: particlesPerRing }, (_, index) => {
      const noise = (salt) => {
        const value = Math.sin((index + 17) * 12.9898 + (ring + salt) * 78.233) * 43758.5453;
        return value - Math.floor(value);
      };
      return {
        angle: (index + noise(1) * 2.4) * step,
        spread: (noise(2) + noise(3) + noise(4) - 1.5) / 1.5,
        size: 0.65 + noise(5) ** 2.4 * 1.35,
        shimmer: noise(6) * 2 * Math.PI,
        tone: Math.min(palette.length - 1, Math.floor(noise(7) ** 1.5 * palette.length)),
        light: 0.49 + noise(8) * 0.51,
      };
    })
  );

  let width = 0;
  let height = 0;
  let frameId = 0;
  let previousFrame = 0;
  let elapsed = 0;

  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = Math.min(window.devicePixelRatio || 1, 1.35);
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
  }

  function ringContour(angle, curve) {
    return 1 + 0.09 * Math.sin(angle * 3 - curve)
      + 0.033 * Math.sin(angle * 6 + curve * 0.9)
      + 0.015 * Math.sin(angle * 11 - curve * 1.7);
  }

  function draw(time) {
    context.clearRect(0, 0, width, height);
    const unit = Math.min(width, height) / 2;
    const centerX = width * (width > 740 ? 0.55 : 0.5);
    const centerY = height * 0.46;
    const outerRadius = width > 740 ? 2.06 : 1.92;
    const innerRadius = 0.36;
    const spacing = (outerRadius - innerRadius) / ringCount;
    for (let ring = 0; ring < ringCount; ring += 1) {
      const phase = ((ring + 0.48 + time * 0.24) % ringCount) / ringCount;
      const radius = innerRadius + (outerRadius - innerRadius) * phase;
      const envelope = Math.min(1, phase * 9, (1 - phase) * 7);
      const curve = phase * 3.2 + time * 0.17;

      context.beginPath();
      for (let sample = 0; sample <= 128; sample += 1) {
        const angle = sample / 128 * 2 * Math.PI;
        const distance = radius * ringContour(angle, curve) * unit;
        const x = centerX + Math.cos(angle) * distance * 1.07;
        const y = centerY + Math.sin(angle) * distance;
        if (sample === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      }
      context.globalAlpha = envelope * 0.13;
      context.strokeStyle = '#548bd4';
      context.lineWidth = 3;
      context.stroke();

      for (const particle of particles[ring]) {
        const angle = particle.angle + time * 0.018;
        const contour = ringContour(angle, curve);
        const fold = Math.abs(Math.cos(angle * 3 + curve * 1.6)) ** 3;
        const depth = particle.spread * spacing * (0.09 + fold * 0.84);
        const distance = (radius * contour + depth) * unit;
        const x = centerX + Math.cos(angle) * distance * 1.07;
        const y = centerY + Math.sin(angle) * distance;
        if (x < -2 || x > width + 2 || y < -2 || y > height + 2) continue;
        const glint = 0.77 + 0.23 * Math.sin(particle.shimmer + time * 1.3);
        context.globalAlpha = envelope * glint * particle.light * (0.94 - fold * 0.19);
        context.fillStyle = palette[particle.tone];
        context.fillRect(x, y, particle.size, particle.size);
      }
    }
    context.globalAlpha = 1;
  }

  function tick(timestamp) {
    if (!previousFrame) previousFrame = timestamp;
    if (timestamp - previousFrame >= 31) {
      elapsed += Math.min(timestamp - previousFrame, 90) / 1000;
      previousFrame = timestamp;
      draw(elapsed);
    }
    frameId = requestAnimationFrame(tick);
  }

  function sync() {
    const active = !motion.matches && !workspace.hidden && !document.hidden;
    if (!active) {
      cancelAnimationFrame(frameId);
      frameId = 0;
      workspace.classList.remove('rings-running');
      return;
    }
    if (!frameId) {
      resize();
      draw(elapsed);
      previousFrame = 0;
      workspace.classList.add('rings-running');
      frameId = requestAnimationFrame(tick);
    }
  }

  new MutationObserver(sync).observe(workspace, { attributes: true, attributeFilter: ['hidden'] });
  window.addEventListener('resize', () => {
    if (frameId) resize();
  }, { passive: true });
  document.addEventListener('visibilitychange', sync);
  motion.addEventListener('change', sync);
  sync();
}
