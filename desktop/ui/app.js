"use strict";

const $ = (id) => document.getElementById(id);
const elements = {
  input: $("midi-input"), output: $("midi-output"), refresh: $("refresh"),
  connect: $("connect"), identity: $("identity"), mode: $("program-mode"),
  enter: $("enter-live"), leave: $("leave-live"), refreshValues: $("refresh-values"),
  status: $("status"),
  connectionState: $("connection-state"), liveState: $("live-state"),
  experimental: $("experimental"), sound: $("sound-select"),
  experimentalSelection: $("experimental-selection"), experimentalSliders: $("experimental-sliders"),
};
const controls = Array.from(document.querySelectorAll("input[data-control]"), (input) => ({
  name: input.dataset.control, input, value: $(`${input.id}-value`),
}));
const envelopes = Array.from(document.querySelectorAll(".envelope-panel"), (panel) => ({
  panel,
  svg: panel.querySelector(".envelope"),
  placeholder: panel.querySelector(".envelope-placeholder"),
  inputs: Object.fromEntries(Array.from(panel.querySelectorAll("input[data-stage]"),
    (input) => [input.dataset.stage, input])),
}));
const state = {
  connected: false, live: false, uncertain: false, busy: false,
  desired: new Map(), timer: null, sending: false, generation: 0, valuesAvailable: false,
  experimental: false, values: {},
};
let dragging = null;

function controlKey(name) {
  const sound = state.experimental ? Number(elements.sound.value) : 1;
  return sound === 1 ? name : `Sound ${sound} ${name}`;
}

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
  elements.experimental.disabled = !state.connected || state.live || state.busy || state.uncertain;
  elements.sound.disabled = !state.live || state.busy || state.uncertain;
  elements.experimentalSelection.hidden = !state.experimental;
  elements.experimentalSliders.hidden = !state.experimental;
  elements.enter.disabled = !state.connected || state.live || state.busy ||
    state.uncertain || !elements.mode.checked;
  elements.leave.disabled = !state.live || state.busy;
  elements.refreshValues.disabled = !state.live || state.uncertain || state.busy ||
    state.sending || state.desired.size > 0;
  for (const control of controls) {
    control.input.disabled = !state.live || state.uncertain || state.busy ||
      !Object.hasOwn(state.values, controlKey(control.name));
  }
  for (const envelope of envelopes) {
    envelope.panel.hidden = envelope.panel.hasAttribute("data-experimental") && !state.experimental;
    const enabled = state.live && !state.uncertain && !state.busy &&
      Object.values(envelope.inputs).every((input) => !input.disabled);
    const visible = state.live && state.valuesAvailable &&
      Object.values(envelope.inputs).every((input) => input.value !== "");
    envelope.svg.toggleAttribute("hidden", !visible);
    envelope.placeholder.hidden = visible;
    envelope.placeholder.textContent = state.live ? "Envelope unavailable for this sound." :
      "Enter Live mode to show the envelope.";
    envelope.svg.setAttribute("aria-disabled", String(!enabled));
    if (!enabled && dragging?.envelope === envelope) dragging = null;
  }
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
  state.values = {};
}

function updateEnvelope(envelope) {
  const {inputs, svg} = envelope;
  const attackX = 66 + Number(inputs.attack.value) * .9;
  const decayX = attackX + 35 + Number(inputs.decay.value) * 89.1 / Number(inputs.decay.max);
  const sustainY = 210 - Number(inputs.sustain.value) * 165 / 99;
  const noteOffX = decayX + 100;
  const releaseX = noteOffX + 30 + Number(inputs.release.value) * .9;
  const points = `36,210 ${attackX},45 ${decayX},${sustainY} ${noteOffX},${sustainY} ${releaseX},210`;
  svg.querySelector(".envelope-line").setAttribute("d", `M ${points.replaceAll(" ", " L ")}`);
  svg.querySelector(".envelope-area").setAttribute("d", `M ${points.replaceAll(" ", " L ")} Z`);
  svg.querySelector(".envelope-note-off").setAttribute("x1", noteOffX);
  svg.querySelector(".envelope-note-off").setAttribute("x2", noteOffX);
  svg.querySelector(".envelope-note-off-label").setAttribute("x", noteOffX);
  for (const [name, x, y] of [
    ["attack", attackX, 45], ["decay-sustain", decayX, sustainY], ["release", releaseX, 210],
  ]) {
    svg.querySelector(`[data-envelope-handle="${name}"]`).setAttribute("transform", `translate(${x} ${y})`);
  }
}

function showSelectedValues() {
  for (const control of controls) {
    const value = state.values[controlKey(control.name)];
    if (value === undefined) {
      control.value.textContent = "--";
      if (control.input.type === "number") control.input.value = "";
    } else {
      if (!Number.isInteger(value) || value < 0 || value > Number(control.input.max)) {
        throw new Error(`Invalid ${control.name} value from the synth.`);
      }
      control.input.value = value;
      control.value.textContent = String(value);
    }
  }
  for (const envelope of envelopes) {
    if (Object.values(envelope.inputs).every((input) => input.value !== "")) updateEnvelope(envelope);
  }
}

function setValues(values) {
  state.values = values;
  if (state.experimental) {
    for (const option of elements.sound.options) {
      const sound = Number(option.value);
      option.disabled = !Object.keys(values).some((name) =>
        sound === 1 ? !name.startsWith("Sound ") || name === "Sound Volume" :
          name.startsWith(`Sound ${sound} `));
    }
    if (elements.sound.selectedOptions[0].disabled) {
      elements.sound.value = Array.from(elements.sound.options).find((option) => !option.disabled).value;
    }
  }
  state.valuesAvailable = true;
  showSelectedValues();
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
      elements.experimental.checked = false;
      state.experimental = false;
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
    const experimental = elements.experimental.checked;
    const result = await request("enter_live", {approved: true, program_mode: true, experimental});
    state.experimental = experimental;
    elements.sound.value = "1";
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
  state.experimental = false;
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
elements.sound.addEventListener("change", () => {
  dragging = null;
  showSelectedValues();
  render();
});
for (const control of controls) {
  control.input.addEventListener("input", () => {
    const value = Number(control.input.value);
    if (control.input.value === "" || !control.input.validity.valid ||
        !Number.isInteger(value) || value < 0 || value > Number(control.input.max)) return;
    control.value.textContent = control.input.value;
    const envelope = envelopes.find(({panel}) => panel.contains(control.input));
    if (envelope && Object.values(envelope.inputs).every((input) => input.value !== "")) {
      updateEnvelope(envelope);
    }
    state.values[controlKey(control.name)] = value;
    state.desired.set(controlKey(control.name), value);
    scheduleSend();
    render();
  });
  control.input.addEventListener("change", () => {
    if (control.input.value === "" || !control.input.validity.valid) {
      control.input.value = control.value.textContent;
      showStatus(`${control.name} must be a whole number from 0 to ${control.input.max}.`, true);
    }
  });
}

for (const envelope of envelopes) {
  const {svg, inputs} = envelope;
  svg.addEventListener("pointerdown", (event) => {
    const handle = event.target.closest("[data-envelope-handle]")?.dataset.envelopeHandle;
    if (!handle || svg.getAttribute("aria-disabled") === "true" || event.button !== 0) return;
    dragging = {envelope, handle, pointerId: event.pointerId};
    svg.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  svg.addEventListener("pointermove", (event) => {
    if (!dragging || dragging.envelope !== envelope || dragging.pointerId !== event.pointerId ||
        !state.live || state.uncertain || state.busy) return;
    const matrix = svg.getScreenCTM();
    if (!matrix) return;
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    const attackX = 66 + Number(inputs.attack.value) * .9;
    const decayX = attackX + 35 + Number(inputs.decay.value) * 89.1 / Number(inputs.decay.max);
    const changes = {};
    if (dragging.handle === "attack") changes.attack = (point.x - 66) / .9;
    if (dragging.handle === "decay-sustain") {
      changes.decay = (point.x - attackX - 35) * Number(inputs.decay.max) / 89.1;
      changes.sustain = (210 - point.y) * 99 / 165;
    }
    if (dragging.handle === "release") changes.release = (point.x - decayX - 130) / .9;
    for (const [name, value] of Object.entries(changes)) {
      const input = inputs[name];
      const rounded = Math.max(0, Math.min(Number(input.max), Math.round(value)));
      if (input.value !== String(rounded)) {
        input.value = rounded;
        input.dispatchEvent(new Event("input", {bubbles: true}));
      }
    }
  });
  for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) {
    svg.addEventListener(event, () => { if (dragging?.envelope === envelope) dragging = null; });
  }
}
clearValues();
render();
refreshPorts();
