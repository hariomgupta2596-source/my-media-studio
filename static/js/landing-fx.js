(() => {
  "use strict";

  const prefersReduced =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // 1. Kinetic Dot-Grid Background Canvas in Hero (inspired by 21st.dev @satoriui/kinetic-grid)
  const hero = document.querySelector(".lp-hero");
  const gridCanvas = document.getElementById("kinetic-grid-canvas");
  if (hero && gridCanvas && !prefersReduced) {
    const gctx = gridCanvas.getContext("2d");
    let gw = 0;
    let gh = 0;
    const gdpr = Math.min(window.devicePixelRatio || 1, 2);
    const spacing = 30;
    const pointer = { x: -9999, y: -9999, active: false };

    function resizeGrid() {
      const rect = hero.getBoundingClientRect();
      gw = Math.max(1, Math.floor(rect.width));
      gh = Math.max(1, Math.floor(rect.height));
      gridCanvas.width = Math.floor(gw * gdpr);
      gridCanvas.height = Math.floor(gh * gdpr);
      gctx.setTransform(gdpr, 0, 0, gdpr, 0, 0);
    }

    hero.addEventListener("pointermove", (e) => {
      const r = hero.getBoundingClientRect();
      pointer.x = e.clientX - r.left;
      pointer.y = e.clientY - r.top;
      pointer.active = true;
    }, { passive: true });

    hero.addEventListener("pointerleave", () => {
      pointer.active = false;
    });

    function drawGrid() {
      gctx.clearRect(0, 0, gw, gh);
      const radius = 150;
      for (let x = spacing * 0.5; x < gw; x += spacing) {
        for (let y = spacing * 0.5; y < gh; y += spacing) {
          let dx = x - pointer.x;
          let dy = y - pointer.y;
          let dist = Math.hypot(dx, dy);
          let px = x;
          let py = y;
          let alpha = 0.14;
          let r = 1.15;

          if (pointer.active && dist < radius && dist > 0.1) {
            const pull = (1 - dist / radius);
            const ease = pull * pull;
            px -= (dx / dist) * ease * 9;
            py -= (dy / dist) * ease * 9;
            alpha = 0.16 + ease * 0.58;
            r = 1.15 + ease * 1.15;
            gctx.fillStyle = `rgba(62, 207, 142, ${alpha.toFixed(3)})`;
          } else {
            gctx.fillStyle = `rgba(255, 255, 255, ${alpha})`;
          }
          gctx.beginPath();
          gctx.arc(px, py, r, 0, Math.PI * 2);
          gctx.fill();
        }
      }
      requestAnimationFrame(drawGrid);
    }

    window.addEventListener("resize", resizeGrid);
    resizeGrid();
    drawGrid();
  }

  // 2. Cursor-Tracking Spotlight Cards (inspired by 21st.dev @jahed/spotlight-card)
  document.querySelectorAll(".bento-card, .stack-card, .lp-cta-box").forEach((card) => {
    card.addEventListener("pointermove", (e) => {
      const r = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${e.clientX - r.left}px`);
      card.style.setProperty("--my", `${e.clientY - r.top}px`);
    }, { passive: true });
  });

  // 3. Scroll-Triggered Stagger Reveals (keeps cards legible even before reveal)
  const animTargets = document.querySelectorAll(".lp-anim");
  if ("IntersectionObserver" in window && !prefersReduced) {
    const io = new IntersectionObserver((entries, obs) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        obs.unobserve(entry.target);
      });
    }, { threshold: 0.08, rootMargin: "0px 0px 40px 0px" });
    animTargets.forEach((el) => io.observe(el));
  } else {
    animTargets.forEach((el) => el.classList.add("is-visible"));
  }
})();
