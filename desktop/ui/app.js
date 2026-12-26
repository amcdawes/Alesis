"use strict";

const $ = (id) => document.getElementById(id);
const elements = {
  input: $("midi-input"), output: $("midi-output"), refresh: $("refresh"),
  connect: $("connect"), identity: $("identity"), mode: $("program-mode"),
  enter: $("enter-live"), leave: $("leave-live"), cutoff: $("cutoff"),
  cutoffValue: $("cutoff-value"), status: $("status"),
  connectionState: $("connection-state"), liveState: $("live-state"),
};
const state = {
  connected: false, live: false, uncertain: false, busy: false,
  desired: null, timer: null, sending: false, generation: 0,
};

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
  elements.cutoff.disabled = !state.live || state.uncertain || state.busy;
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
  state.desired = null;
  clearTimeout(state.timer);
  state.timer = null;
}

function fail(error, fallbackUncertain = false) {
  state.uncertain = state.uncertain || error.uncertain === true || fallbackUncertain;
  if (state.uncertain) {
    state.live = false;
    cancelPending();
    elements.cutoffValue.textContent = "--";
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
      elements.cutoffValue.textContent = "--";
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
    elements.cutoff.value = result.values["Filter Cutoff"];
    elements.cutoffValue.textContent = elements.cutoff.value;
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
  elements.cutoffValue.textContent = "--";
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

function scheduleSend() {
  clearTimeout(state.timer);
  state.timer = setTimeout(sendLatest, 150);
}

async function sendLatest() {
  state.timer = null;
  if (!state.live || state.sending || state.desired === null) return;
  const generation = state.generation;
  const value = state.desired;
  state.desired = null;
  state.sending = true;
  try {
    await request("change", {name: "Filter Cutoff", value});
    if (!state.live || generation !== state.generation) return;
    await request("flush");
    if (state.live && generation === state.generation) {
      showStatus(`Filter Cutoff ${value}: provisional read-back matched.`);
    }
  } catch (error) {
    if (generation === state.generation) fail(error, true);
  } finally {
    state.sending = false;
    if (state.live && state.desired !== null) scheduleSend();
  }
}

elements.refresh.addEventListener("click", refreshPorts);
elements.connect.addEventListener("click", connect);
elements.mode.addEventListener("change", render);
elements.enter.addEventListener("click", enterLive);
elements.leave.addEventListener("click", leaveLive);
elements.cutoff.addEventListener("input", () => {
  elements.cutoffValue.textContent = elements.cutoff.value;
  state.desired = Number(elements.cutoff.value);
  scheduleSend();
});
render();
refreshPorts();
