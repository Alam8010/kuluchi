// He wakes up shortly after the page opens. A click sends him to sleep, or wakes him again.
const hero = document.getElementById("hero"), bird = document.getElementById("bird");
function wake(on) {
  hero.classList.toggle("up", on);
  bird.setAttribute("aria-pressed", on);
}
const first = setTimeout(() => wake(true), matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 1400);
bird.addEventListener("click", () => {
  clearTimeout(first);
  wake(!hero.classList.contains("up"));
});
