"use strict";

const preview = document.getElementById("sheet-preview");
const sheetInput = document.getElementById("sheet");
const cellInput = document.getElementById("cell");
const previewStatus = document.getElementById("preview-status");
let previewRequest;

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
    previewStatus.textContent = "Click a formula cell to select it for repair.";
  } catch (error) {
    if (error.name !== "AbortError") previewStatus.textContent = "Preview unavailable. You can still enter the cell address.";
  }
}

if (preview) {
  sheetInput.addEventListener("change", refreshPreview);
  cellInput.addEventListener("change", refreshPreview);
  preview.addEventListener("click", (event) => {
    const cell = event.target.closest("[data-cell]");
    if (!cell) return;
    cellInput.value = cell.dataset.cell;
    cellInput.focus({ preventScroll: true });
    refreshPreview();
  });
}

const repairForm = document.getElementById("repair-form");
if (repairForm) {
  const runButton = repairForm.querySelector(".run-button");
  const runStatus = document.getElementById("run-status");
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
