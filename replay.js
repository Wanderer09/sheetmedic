"use strict";

const byId = (id) => document.getElementById(id);
const panel = byId("activity-body");
const stepsList = byId("steps");
const playControl = byId("play");
const nextControl = byId("next");
const resetControl = byId("reset");
let selectedCase = 0;
let method = "react";
let position = 0;
let timer = null;

function makeNode(tag, contents, className) {
  const node = document.createElement(tag);
  node.textContent = contents;
  if (className) node.className = className;
  return node;
}

function choices(id, entries, select) {
  const buttons = entries.map(([key, name]) => {
    const button = makeNode("button", name);
    button.type = "button";
    button.addEventListener("click", () => select(key));
    byId(id).append(button);
    return [key, button];
  });
  return (active) => {
    for (const [key, button] of buttons) button.setAttribute("aria-pressed", String(key === active));
  };
}

const markCase = choices("case-options", CASES.map((row, i) => [i, row.label]), (key) => {
  if (key === selectedCase) return;
  selectedCase = key;
  showCase();
});
const markMethod = choices("methods", METHODS, (key) => {
  if (key === method) return;
  method = key;
  markMethod(method);
  reset();
});

function currentSteps() {
  const active = CASES[selectedCase];
  return [active.start, ...active.runs[method]];
}

function updateControls() {
  const total = currentSteps().length;
  const finished = position >= total;
  playControl.textContent = timer ? "暂停" : finished ? "重播" : "播放";
  nextControl.disabled = finished;
  resetControl.disabled = position === 0;
  byId("progress").textContent = `${position} / ${total} 步`;
  byId("hint").hidden = position !== 0;
}

function stop() {
  clearInterval(timer);
  timer = null;
}

function reset() {
  stop();
  position = 0;
  stepsList.replaceChildren();
  panel.scrollTop = 0;
  updateControls();
}

function showCase() {
  const active = CASES[selectedCase];
  const image = `./assets/${active.asset}`;
  byId("case-title").textContent = active.label;
  byId("case-request").textContent = active.request;
  byId("case-id").textContent = `FoRepBench · ${active.id}`;
  byId("round").textContent = `第 ${active.round} 轮`;
  byId("figure").src = image;
  byId("figure").alt = active.alt;
  byId("figure-link").href = image;
  byId("zoom-link").href = image;
  markCase(selectedCase);
  reset();
}

function advance() {
  const steps = currentSteps();
  if (position >= steps.length) return;
  const step = steps[position++];
  const item = makeNode("li", "", "step");
  if (step.state) item.dataset.state = step.state;
  const body = document.createElement("div");
  body.append(makeNode("h3", step.title), makeNode("p", step.description));
  if (step.formula) body.append(makeNode("pre", step.formula));
  item.append(makeNode("span", String(position), "step-index"), body);
  stepsList.append(item);
  panel.scrollTop = panel.scrollHeight;
  if (position === steps.length) stop();
  updateControls();
}

playControl.addEventListener("click", () => {
  if (timer) {
    stop();
    updateControls();
    return;
  }
  if (position === currentSteps().length) reset();
  advance();
  if (position < currentSteps().length) timer = setInterval(advance, 1500);
  updateControls();
});
nextControl.addEventListener("click", () => {
  stop();
  advance();
});
resetControl.addEventListener("click", reset);
markMethod(method);
showCase();
