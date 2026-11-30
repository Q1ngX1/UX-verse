const prediction = new URLSearchParams(location.search).get("prediction") !== "off";
const menu = document.querySelector(".route-menu");
const buttons = [...menu.querySelectorAll("button")];
let active = null;
let anchor = null;
let previousX = null;

function panel(button) {
  return document.getElementById(button.getAttribute("aria-controls"));
}

function activate(button) {
  active = button;
  anchor = null;
  for (const item of buttons) {
    item.setAttribute("aria-expanded", String(item === button));
    panel(item).hidden = item !== button;
  }
}

function movingTowardPanel(x, y) {
  if (!prediction || !anchor || x <= previousX || x <= anchor.x) return false;
  const edge = panel(active).getBoundingClientRect();
  if (x >= edge.left || edge.left <= anchor.x) return false;
  const fraction = (x - anchor.x) / (edge.left - anchor.x);
  const top = anchor.y + (edge.top - anchor.y) * fraction;
  const bottom = anchor.y + (edge.bottom - anchor.y) * fraction;
  return y >= top && y <= bottom;
}

menu.addEventListener("pointermove", event => {
  if (event.pointerType !== "mouse") return;
  const {clientX: x, clientY: y} = event;
  const button = event.target.closest("button");
  if (button && button !== active && !movingTowardPanel(x, y)) activate(button);
  if (button && button === active) anchor = {x, y};
  if (!button) anchor = null;
  previousX = x;
});

menu.addEventListener("pointerleave", () => {
  anchor = null;
  previousX = null;
  if (!menu.contains(document.activeElement)) activate(null);
});

for (const button of buttons) {
  button.addEventListener("click", () => activate(button));
}

menu.addEventListener("keydown", event => {
  if (event.key === "Escape" && active) {
    const button = active;
    activate(null);
    button.focus();
  }
});
