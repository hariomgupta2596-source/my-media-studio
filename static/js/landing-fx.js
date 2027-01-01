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
          const dx = x - pointer.x;
          const dy = y - pointer.y;
          const dist = Math.hypot(dx, dy);
          let px = x;
          let py = y;
          let alpha = 0.14;
          let r = 1.15;

          if (pointer.active && dist < radius && dist > 0.1) {
            const pull = 1 - dist / radius;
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

  // 3. Continuous Scroll-Linked Parallax (Hero depth + subtle bento drift)
  const heroInner = document.querySelector(".lp-hero-parallax");
  const ruler = document.querySelector(".lp-ruler");
  const bentoCards = document.querySelectorAll(".bento-card");
  const scrollEls = document.querySelectorAll("[data-scroll-anim]");
  const revealImmediately = (el) => el.classList.add("is-in");
  let scrollRaf = false;

  function applyScrollMotion() {
    const sy = window.scrollY || 0;
    const vh = window.innerHeight || 900;
    if (heroInner && sy < 1100) {
      const ratio = Math.min(1, sy / 680);
      heroInner.style.transform = `translate3d(0, ${(sy * 0.12).toFixed(1)}px, 0) scale(${(1 - ratio * 0.045).toFixed(4)})`;
      heroInner.style.opacity = `${Math.max(0.28, 1 - ratio * 0.72).toFixed(3)}`;
    }
    if (ruler && sy < 900) {
      ruler.style.transform = `translate3d(${(-sy * 0.06).toFixed(1)}px, 0, 0)`;
    }
    // Gentle vertical depth offset on alternating bento columns while scrolling
    if (window.innerWidth > 960) {
      bentoCards.forEach((card, i) => {
        const rect = card.getBoundingClientRect();
        if (rect.bottom < -100 || rect.top > vh + 100) return;
        const progress = (rect.top + rect.height * 0.5 - vh * 0.5) / vh;
        const shift = progress * (i % 2 === 0 ? 12 : -10);
        card.style.setProperty("--scroll-shift", `${shift.toFixed(1)}px`);
      });
    }
    // Ensure rapid scroll jumps immediately reveal elements in or above the viewport
    scrollEls.forEach((el) => {
      if (el.classList.contains("is-in")) return;
      const rect = el.getBoundingClientRect();
      if (rect.top < vh * 0.98) {
        revealImmediately(el);
      }
    });
    scrollRaf = false;
  }

  if (!prefersReduced) {
    window.addEventListener("scroll", () => {
      if (!scrollRaf) {
        requestAnimationFrame(applyScrollMotion);
        scrollRaf = true;
      }
    }, { passive: true });
    applyScrollMotion();
  }

  // 4. Staggered Scroll-Triggered Reveals across every section
  if ("IntersectionObserver" in window && !prefersReduced) {
    const observer = new IntersectionObserver((entries, obs) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        const el = entry.target;
        const delay = Number(el.dataset.delay || 0);
        if (delay > 0) {
          el.style.transitionDelay = `${delay}ms`;
        }
        revealImmediately(el);
        obs.unobserve(el);
      });
    }, { threshold: 0.01, rootMargin: "0px 0px 80px 0px" });

    scrollEls.forEach((el) => observer.observe(el));

    // Reveal target section immediately when clicking navbar anchor links (#features, #compare, #faq, #about)
    document.querySelectorAll('a[href^="#"]').forEach((anchor) => {
      anchor.addEventListener("click", () => {
        const id = anchor.getAttribute("href").slice(1);
        const section = id ? document.getElementById(id) : null;
        if (!section) return;
        section.querySelectorAll("[data-scroll-anim]").forEach(revealImmediately);
      });
    });
  } else {
    scrollEls.forEach(revealImmediately);
  }
})();
