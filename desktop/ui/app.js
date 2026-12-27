"use strict";

const $ = (id) => document.getElementById(id);
const elements = {
  input: $("midi-input"), output: $("midi-output"), refresh: $("refresh"),
  connect: $("connect"), identity: $("identity"), mode: $("program-mode"),
  enter: $("enter-live"), leave: $("leave-live"), refreshValues: $("refresh-values"),
  status: $("status"), envelope: $("envelope"), envelopePlaceholder: $("envelope-placeholder"),
  connectionState: $("connection-state"), liveState: $("live-state"),
};
const controls = Array.from(document.querySelectorAll("input[data-control]"), (input) => ({
  name: input.dataset.control, input, value: $(`${input.id}-value`),
}));
const envelopeInputs = {
  attack: $("amp-attack"), decay: $("amp-decay"),
  sustain: $("amp-sustain"), release: $("amp-release"),
};
const state = {
  connected: false, live: false, uncertain: false, busy: false,
  desired: new Map(), timer: null, sending: false, generation: 0, valuesAvailable: false,
};
let dragging = null;

function showStatus(message, error = false) {
  elements.status.textContent = message;
  elements.status.classList.toggle("error", error);
}

function render() {
  elements.input.disabled = state.connected || state.busy;
  elements.output.disabled = state.connected || state.busy;
  elements.refresh.disabled = state.connected || state.busy;
  elements.connect.disabled = state.busy;
  elements.connect.textContent = state.connected ? "Disconnect" : "Connect";
  elements.mode.disabled = !state.connected || state.live || state.busy || state.uncertain;
  elements.enter.disabled = !state.connected || state.live || state.busy ||
    state.uncertain || !elements.mode.checked;
  elements.leave.disabled = !state.live || state.busy;
  elements.refreshValues.disabled = !state.live || state.uncertain || state.busy ||
    state.sending || state.desired.size > 0;
  for (const control of controls) {
    control.input.disabled = !state.live || state.uncertain || state.busy;
  }
  const envelopeEnabled = state.live && !state.uncertain && !state.busy;
  const envelopeVisible = state.live && state.valuesAvailable;
  elements.envelope.toggleAttribute("hidden", !envelopeVisible);
  elements.envelopePlaceholder.hidden = envelopeVisible;
  elements.envelope.setAttribute("aria-disabled", String(!envelopeEnabled));
  if (!envelopeEnabled) dragging = null;
  elements.connectionState.textContent = state.connected ? "Connected" : "Disconnected";
  elements.connectionState.classList.toggle("active", state.connected);
  elements.liveState.textContent = state.uncertain ? "State uncertain" :
    state.live ? "Live mode on" : "Live mode off";
  elements.liveState.classList.toggle("active", state.live && !state.uncertain);
}

async function request(method, params = {}) {
  if (!window.__TAURI__) throw new Error("The Tauri application bridge is unavailable.");
  let response;
  try {
    response = await window.__TAURI__.core.invoke("service_request", {method, params});
  } catch (error) {
    throw error instanceof Error ? error : new Error(String(error));
  }
  if (!response.ok) {
    const error = new Error(response.error.message);
    error.uncertain = response.error.uncertain;
    throw error;
  }
  return response.result;
}

function cancelPending() {
  state.generation += 1;
  state.desired.clear();
  clearTimeout(state.timer);
  state.timer = null;
}

function clearValues() {
  for (const control of controls) {
    control.value.textContent = "--";
    if (control.input.type === "number") control.input.value = "";
  }
  state.valuesAvailable = false;
}

function updateEnvelope() {
  const attackX = 66 + Number(envelopeInputs.attack.value) * .9;
  const decayX = attackX + 35 + Number(envelopeInputs.decay.value) * .9;
  const sustainY = 210 - Number(envelopeInputs.sustain.value) * 165 / 99;
  const noteOffX = decayX + 100;
  const releaseX = noteOffX + 30 + Number(envelopeInputs.release.value) * .9;
  const points = `36,210 ${attackX},45 ${decayX},${sustainY} ${noteOffX},${sustainY} ${releaseX},210`;
  $("envelope-line").setAttribute("d", `M ${points.replaceAll(" ", " L ")}`);
  $("envelope-area").setAttribute("d", `M ${points.replaceAll(" ", " L ")} Z`);
  $("envelope-note-off").setAttribute("x1", noteOffX);
  $("envelope-note-off").setAttribute("x2", noteOffX);
  $("envelope-note-off-label").setAttribute("x", noteOffX);
  for (const [name, x, y] of [
    ["attack", attackX, 45], ["decay", decayX, sustainY],
    ["sustain", decayX + 50, sustainY], ["release", releaseX, 210],
  ]) {
    $(`envelope-${name}`).setAttribute("cx", x);
    $(`envelope-${name}`).setAttribute("cy", y);
  }
}

function setValues(values) {
  for (const control of controls) {
    const value = values[control.name];
    if (!Number.isInteger(value) || value < 0 || value > 99) {
      throw new Error(`Invalid ${control.name} value from the synth.`);
    }
  }
  for (const control of controls) {
    control.input.value = values[control.name];
    control.value.textContent = control.input.value;
  }
  state.valuesAvailable = true;
  updateEnvelope();
}

function fail(error, fallbackUncertain = false) {
  state.uncertain = state.uncertain || error.uncertain === true || fallbackUncertain;
  if (state.uncertain) {
    state.live = false;
    cancelPending();
    clearValues();
  }
  showStatus(`${error.message}${state.uncertain ?
    " Inspect the synth before reconnecting; its state is uncertain." : ""}`, true);
  render();
}

function fillPorts(select, values, placeholder) {
  select.replaceChildren(new Option(placeholder, ""));
  for (const name of values) select.add(new Option(name, name));
}

async function refreshPorts() {
  state.busy = true;
  render();
  try {
    const ports = await request("ports");
    fillPorts(elements.input, ports.inputs, "Select input");
    fillPorts(elements.output, ports.outputs, "Select output");
    showStatus("Select both MIDI ports and connect.");
  } catch (error) {
    fail(error);
  } finally {
    state.busy = false;
    render();
  }
}

async function connect() {
  if (!state.connected && (!elements.input.value || !elements.output.value)) {
    showStatus("Select both MIDI ports.", true);
    return;
  }
  const disconnecting = state.connected;
  if (disconnecting) {
    state.live = false;
    cancelPending();
  }
  state.busy = true;
  render();
  try {
    if (disconnecting) {
      await request("disconnect");
      state.connected = false;
      state.uncertain = false;
      elements.mode.checked = false;
      elements.identity.textContent = "No synth connected.";
      clearValues();
      showStatus("Disconnected.");
    } else {
      const identity = await request("connect", {
        input_name: elements.input.value, output_name: elements.output.value,
      });
      state.connected = true;
      elements.identity.textContent = `${identity.model} revision ${identity.revision}`;
      showStatus("Connected. Confirm Program mode before entering Live mode.");
    }
  } catch (error) {
    fail(error, disconnecting);
  } finally {
    state.busy = false;
    render();
  }
}

async function enterLive() {
  if (!elements.mode.checked) return;
  state.busy = true;
  render();
  try {
    const result = await request("enter_live", {approved: true, program_mode: true});
    setValues(result.values);
    state.live = true;
    showStatus("Live mode on. Changes edit the current Program.");
  } catch (error) {
    fail(error);
  } finally {
    state.busy = false;
    render();
  }
}

async function leaveLive() {
  state.live = false;
  cancelPending();
  clearValues();
  state.busy = true;
  render();
  try {
    const result = await request("leave_live");
    state.uncertain = result.uncertain;
    showStatus(state.uncertain ? "Live mode stopped; synth state is uncertain." :
      "Live mode off. Unsent changes were discarded.", state.uncertain);
  } catch (error) {
    fail(error, true);
  } finally {
    state.busy = false;
    render();
  }
}

async function refreshValues() {
  state.busy = true;
  render();
  try {
    const result = await request("refresh");
    setValues(result.values);
    showStatus("Values refreshed from the synth.");
  } catch (error) {
    fail(error);
  } finally {
    state.busy = false;
    render();
  }
}

function scheduleSend() {
  clearTimeout(state.timer);
  state.timer = setTimeout(sendLatest, 150);
}

async function sendLatest() {
  state.timer = null;
  if (!state.live || state.sending || state.desired.size === 0) return;
  const generation = state.generation;
  const changes = new Map(state.desired);
  state.desired.clear();
  state.sending = true;
  render();
  try {
    for (const [name, value] of changes) {
      if (!state.live || generation !== state.generation) return;
      await request("change", {name, value});
    }
    if (!state.live || generation !== state.generation) return;
    await request("flush");
    if (state.live && generation === state.generation) {
      showStatus("Changes sent; not read back.");
    }
  } catch (error) {
    if (generation === state.generation) fail(error, true);
  } finally {
    state.sending = false;
    if (state.live && state.desired.size > 0) scheduleSend();
    render();
  }
}

elements.refresh.addEventListener("click", refreshPorts);
elements.connect.addEventListener("click", connect);
elements.mode.addEventListener("change", render);
elements.enter.addEventListener("click", enterLive);
elements.leave.addEventListener("click", leaveLive);
elements.refreshValues.addEventListener("click", refreshValues);
for (const control of controls) {
  control.input.addEventListener("input", () => {
    const value = Number(control.input.value);
    if (control.input.value === "" || !control.input.validity.valid ||
        !Number.isInteger(value) || value < 0 || value > 99) return;
    control.value.textContent = control.input.value;
    if (control.input.type === "number") updateEnvelope();
    state.desired.set(control.name, value);
    scheduleSend();
    render();
  });
  control.input.addEventListener("change", () => {
    if (control.input.value === "" || !control.input.validity.valid) {
      control.input.value = control.value.textContent;
      showStatus(`${control.name} must be a whole number from 0 to 99.`, true);
    }
  });
}

elements.envelope.addEventListener("pointerdown", (event) => {
  const handle = event.target.dataset.envelopeHandle;
  if (!handle || !state.live || state.uncertain || state.busy || event.button !== 0) return;
  dragging = {handle, pointerId: event.pointerId};
  elements.envelope.setPointerCapture(event.pointerId);
  event.preventDefault();
});
elements.envelope.addEventListener("pointermove", (event) => {
  if (!dragging || dragging.pointerId !== event.pointerId ||
      !state.live || state.uncertain || state.busy) return;
  const matrix = elements.envelope.getScreenCTM();
  if (!matrix) return;
  const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
  const attackX = 66 + Number(envelopeInputs.attack.value) * .9;
  const decayX = attackX + 35 + Number(envelopeInputs.decay.value) * .9;
  let value;
  if (dragging.handle === "attack") value = (point.x - 66) / .9;
  if (dragging.handle === "decay") value = (point.x - attackX - 35) / .9;
  if (dragging.handle === "sustain") value = (210 - point.y) * 99 / 165;
  if (dragging.handle === "release") value = (point.x - decayX - 130) / .9;
  const input = envelopeInputs[dragging.handle];
  const rounded = Math.max(0, Math.min(99, Math.round(value)));
  if (input.value !== String(rounded)) {
    input.value = rounded;
    input.dispatchEvent(new Event("input", {bubbles: true}));
  }
});
elements.envelope.addEventListener("pointerup", () => { dragging = null; });
elements.envelope.addEventListener("pointercancel", () => { dragging = null; });
elements.envelope.addEventListener("lostpointercapture", () => { dragging = null; });
clearValues();
render();
refreshPorts();
