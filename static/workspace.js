"use strict";

const preview = document.getElementById("sheet-preview");
const sheetInput = document.getElementById("sheet");
const cellInput = document.getElementById("cell");
const modeInput = document.getElementById("mode");
const previewStatus = document.getElementById("preview-status");
let previewRequest;

function previewHint() {
  return modeInput.value === "chain"
    ? "SheetMedic will locate the result from your request."
    : "Click a formula cell to select it for repair.";
}

async function refreshPreview() {
  previewRequest?.abort();
  const request = new AbortController();
  previewRequest = request;
  const params = new URLSearchParams({ sheet: sheetInput.selectedIndex, cell: cellInput.value });
  try {
    const response = await fetch(`${preview.dataset.url}?${params}`, { signal: request.signal });
    if (!response.ok) throw new Error("Preview request failed");
    const fragment = await response.text();
    if (request.signal.aborted) return;
    preview.innerHTML = fragment;
    previewStatus.textContent = previewHint();
  } catch (error) {
    if (error.name !== "AbortError") previewStatus.textContent = "Worksheet preview unavailable.";
  }
}

if (preview) {
  sheetInput.addEventListener("change", refreshPreview);
  cellInput.addEventListener("change", refreshPreview);
  preview.addEventListener("click", (event) => {
    const cell = event.target.closest("[data-cell]");
    if (!cell) return;
    cellInput.value = cell.dataset.cell;
    if (modeInput.value !== "chain") cellInput.focus({ preventScroll: true });
    refreshPreview();
  });
}

const repairForm = document.getElementById("repair-form");
if (repairForm) {
  const runButton = repairForm.querySelector(".run-button");
  const runStatus = document.getElementById("run-status");
  function updateMode() {
    const chain = modeInput.value === "chain";
    cellInput.required = !chain;
    repairForm.querySelectorAll("[data-single-cell]").forEach((field) => {
      field.hidden = chain;
      if (field instanceof HTMLFieldSetElement) field.disabled = chain;
    });
    previewStatus.textContent = previewHint();
  }
  modeInput.addEventListener("change", updateMode);
  updateMode();
  repairForm.addEventListener("submit", () => {
    runButton.disabled = true;
    runStatus.hidden = false;
    repairForm.setAttribute("aria-busy", "true");
  });
  window.addEventListener("pageshow", () => {
    runButton.disabled = false;
    runStatus.hidden = true;
    repairForm.removeAttribute("aria-busy");
  });
}
