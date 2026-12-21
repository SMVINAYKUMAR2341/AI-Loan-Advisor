import { useLayoutEffect, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUpRight, MessageCircle } from "lucide-react";
import { gsap } from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";

import { createBankScene } from "./BankScene";

gsap.registerPlugin(ScrollTrigger);
const stops = [0, .68, 1];
const labels = ["Entrance", "Banking hall", "Reception"];
const clamp = (n: number) => Math.max(0, Math.min(1, n));

export default function BankJourney() {
  const root = useRef<HTMLElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const scene = useRef<HTMLDivElement>(null);
  const slider = useRef<HTMLInputElement>(null);

  const travel = useRef<gsap.core.Tween | null>(null);
  const [chapter, setChapter] = useState(0);

  useLayoutEffect(() => {
    const frame = stage.current, host = scene.current, dial = slider.current;
    const title = frame.querySelector("h1");
    const slides = [...frame.querySelectorAll<HTMLElement>(".la-copy")];
    // Start decoding the hidden views before the doors swing open.
    for (const url of ["/doors.png", "/hall.png", "/reception.png"]) {
      const photo = new Image();
      photo.src = url;
      void photo.decode().catch(() => { /* CSS still loads the image on demand. */ });
    }
    const bank = createBankScene(host);
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    const state = { progress: 0, pointer: 0 };

    function paint() {
      const p = state.progress;
      const current = p < .58 ? 0 : p < .81 ? 1 : 2;
      setChapter(current);
      const visible = [
        1 - clamp((p - .018) / .098),
        clamp((p - .58) / .065) * (1 - clamp((p - .71) / .07)),
        clamp((p - .84) / .12),
      ];
      slides.forEach((slide, i) => {
        const opacity = visible[i];
        slide.style.opacity = String(opacity);
        slide.style.visibility = opacity > 0 ? "visible" : "hidden";
        slide.inert = opacity < .45;
        slide.style.transform = motion.matches ? "" : "translateY(" + ((1 - opacity) * (p > stops[i] ? -22 : 22)) + "px)";
      });
      title.style.opacity = String(visible[0]);
      title.style.transform = "translateY(" + (-60 * (1 - visible[0])) + "%)";
      dial.value = String(Math.round(100 * p));
      dial.setAttribute("aria-valuetext", labels[current] + ", " + dial.value + "%");
      frame.style.setProperty("--veil", String(Math.max(visible[1],visible[2])));
      frame.style.setProperty("--desk", String(visible[2]));
      frame.style.setProperty("--track", dial.value + "%");
      bank.draw(p, motion.matches ? 0 : state.pointer);
    }

    // Native scrolling, keyboard navigation and the slider share the same timeline.
    const sync = (trigger: ScrollTrigger) => {
      state.progress = trigger.progress;
      paint();
    };
    const trigger = ScrollTrigger.create({
      trigger: root.current, start: "top top",
      end: () => "+=" + (root.current.offsetHeight - frame.offsetHeight),
      onUpdate: sync, onRefresh: sync,
    });
    sync(trigger);
    const observer = new ResizeObserver(() => { bank.resize(); trigger.refresh(); });
    observer.observe(host);
    const move = gsap.quickTo(state, "pointer", { duration: .55, ease: "power2.out", onUpdate: paint });
    const follow = (e: PointerEvent) => {
      if (!motion.matches && e.pointerType === "mouse") move(e.clientX / innerWidth * 2 - 1);
    };
    const cancel = () => travel.current?.kill();
    frame.addEventListener("pointermove", follow);
    window.addEventListener("wheel", cancel, { passive: true });
    window.addEventListener("touchstart", cancel, { passive: true });
    window.addEventListener("keydown", cancel);
    window.addEventListener("pointerdown", cancel);
    return () => {
      cancel();
      observer.disconnect();
      frame.removeEventListener("pointermove", follow);
      window.removeEventListener("wheel", cancel);
      window.removeEventListener("touchstart", cancel);
      window.removeEventListener("keydown", cancel);
      window.removeEventListener("pointerdown", cancel);
      move.tween.kill();
      trigger.kill();
      bank.dispose();
    };
  }, []);

  function seek(progress: number, duration = 0) {
    travel.current?.kill();
    const section = root.current;
    const distance = section.offsetHeight - stage.current.offsetHeight;
    const y = section.getBoundingClientRect().top + scrollY + (progress > 1 ? section.offsetHeight : progress * distance);
    const scroll = (top: number) => window.scrollTo({ top, behavior: "instant" });
    if (!duration) return scroll(y);
    const target = { y: scrollY };
    travel.current = gsap.to(target, {
      y, duration, ease: "power1.inOut", onUpdate: () => scroll(target.y),
    });
  }

  function go(index: number) {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    seek(stops[index] ?? 2, reduced ? 0 : index === 3 ? .7 : index === 2 ? 1.7 : 2.8);
  }

  return <section ref={root} className="la-journey" aria-label="Explore LoanAdvisor">
    <div ref={stage} className="la-stage">
      <div className="la-picture" ref={scene}>
        <h1>Personal loans</h1>
      </div>
      <div className="la-shade" />
      <div className="la-copy la-opening">
        <p>See what you could borrow<br/>and plan your monthly payments.</p>
        <a className="la-primary" href="/estimate">Private estimate <ArrowUpRight/></a>
      </div>
      <div className="la-copy la-hall-copy">
        <h2>What would I<br/>pay each month?</h2>
        <a className="la-primary" href="#calculator">Calculate my EMI <ArrowDown/></a>
      </div>
      <div className="la-copy la-welcome">
        <h2>How can we<br/>help you?</h2>
        <div className="la-actions">
          <button className="la-primary" onClick={() => window.dispatchEvent(new Event("loan:chat"))}>
            <MessageCircle/> Ask the advisor
          </button>
          <a className="la-text" href="#how-it-works">How to apply <ArrowDown/></a>
        </div>
      </div>
      <div className="la-controls">
        <button onClick={() => {
          if (chapter === 2) go(3);
          else seek(stops[2], chapter === 0 ? 6.4 : 2.6);
        }} className="la-enter">
          <span><ArrowDown/></span>{["Enter bank","Visit reception","How it works"][chapter]}
        </button>
        <div className="la-switch">
          <div className="la-counter" aria-live="polite"><span className="sr-only">{labels[chapter]} </span>0{chapter+1}<input ref={slider} className="la-line" type="range" aria-label="Bank tour progress" min="0" max="100" defaultValue="0" onChange={e => seek(Number(e.currentTarget.value) / 100)}/><span>03</span></div>
          <button aria-label={"Go to " + labels[(chapter + 2) % 3]} onClick={() => go((chapter + 2) % 3)}><ArrowLeft/></button>
          <button aria-label={"Go to " + labels[(chapter + 1) % 3]} onClick={() => go((chapter + 1) % 3)}><ArrowRight/></button>
        </div>
      </div>
    </div>
  </section>;
}
