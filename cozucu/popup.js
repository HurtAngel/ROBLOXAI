const modelEl = document.getElementById("model");
const promptEl = document.getElementById("prompt");

chrome.storage.local.get(["model", "prompt"], (res) => {
  if (res.model) modelEl.value = res.model;
  if (res.prompt) promptEl.value = res.prompt;
});

modelEl.addEventListener("change", () => {
  chrome.storage.local.set({ model: modelEl.value });
});

promptEl.addEventListener("input", () => {
  chrome.storage.local.set({ prompt: promptEl.value.trim() });
});
