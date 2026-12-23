const $ = (s) => document.querySelector(s);
let items = [], nameA = "Person A", nameB = "Person B";

const storedEndpoint = () => { try { return localStorage.getItem("pushEndpoint") || ""; } catch (e) { return ""; } };
const storeEndpoint = (v) => { try { v ? localStorage.setItem("pushEndpoint", v) : localStorage.removeItem("pushEndpoint"); } catch (e) {} };

// The server skips this device when it sends "someone changed something" notifications.
const api = (url, method = "GET", body) =>
  fetch(url, {
    method,
    headers: { "Content-Type": "application/json", "X-Push-Endpoint": storedEndpoint() },
    body: body ? JSON.stringify(body) : undefined,
  }).then((r) => r.json());

const patch = (id, data) => api(`/api/items/${id}`, "PATCH", data);
const fmt = (n) => Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function updateTotals() {
  // sign +1: A borrowed (A owes B). sign -1: A spent (B owes A). Paid lines are excluded.
  const total = items.filter((i) => !i.paid).reduce((s, i) => s + i.sign * i.amount, 0);
  const t = $("#total");
  t.textContent = (total < 0 ? "-" : "") + fmt(total);
  t.classList.toggle("neg", total < 0);
  const rounded = Math.round(total * 100);
  $("#summary").textContent =
    rounded > 0 ? `${nameA} pays ${nameB}` : rounded < 0 ? `${nameB} pays ${nameA}` : "All settled";
}

function updateNames() {
  $("#lgA").textContent = nameA;
  $("#lgA2").textContent = nameA;
  updateTotals();
}

function signBtn(item, btn) {
  btn.textContent = item.sign > 0 ? "+" : "−";
  btn.className = "sign " + (item.sign > 0 ? "plus" : "minus");
  btn.title = item.sign > 0 ? "Borrowed" : "Spent";
}

function render() {
  const list = $("#list"), done = $("#done");
  list.innerHTML = "";
  done.innerHTML = "";
  items.forEach((item) => {
    const li = document.createElement("li");
    li.className = item.paid ? "paid" : "";

    const tick = document.createElement("input");
    tick.type = "checkbox"; tick.className = "tick"; tick.checked = item.paid;
    tick.onchange = () => {
      item.paid = tick.checked;
      patch(item.id, { paid: item.paid });
      render();
    };

    const desc = document.createElement("input");
    desc.className = "desc"; desc.placeholder = "Description"; desc.value = item.description;
    desc.onchange = () => { item.description = desc.value; patch(item.id, { description: desc.value }); };

    const amt = document.createElement("input");
    amt.className = "amt"; amt.type = "number"; amt.inputMode = "decimal"; amt.step = "0.01"; amt.min = "0";
    amt.placeholder = "0.00"; amt.value = item.amount || "";
    amt.oninput = () => { item.amount = parseFloat(amt.value) || 0; updateTotals(); };
    amt.onchange = () => patch(item.id, { amount: item.amount });

    const row2 = document.createElement("div");
    row2.className = "row2";

    const sign = document.createElement("button");
    signBtn(item, sign);
    sign.onclick = () => {
      item.sign = -item.sign;
      signBtn(item, sign);
      patch(item.id, { sign: item.sign });
      updateTotals();
    };

    const rec = document.createElement("button");
    rec.className = "rec" + (item.recurring ? " on" : "");
    rec.textContent = "↻ Monthly";
    rec.onclick = () => {
      item.recurring = !item.recurring;
      rec.classList.toggle("on", item.recurring);
      end.hidden = !item.recurring;
      patch(item.id, { recurring: item.recurring });
    };

    const end = document.createElement("input");
    end.type = "date"; end.className = "end"; end.value = item.end_date || "";
    end.title = "Stop recurring after this date (leave empty to repeat forever)";
    end.hidden = !item.recurring;
    end.onchange = () => { item.end_date = end.value; patch(item.id, { end_date: end.value }); };

    const spacer = document.createElement("span");
    spacer.className = "spacer";

    const del = document.createElement("button");
    del.className = "del"; del.textContent = "×"; del.title = "Delete";
    del.onclick = () => {
      if (!confirm("Delete this line?")) return;
      items = items.filter((i) => i.id !== item.id);
      api(`/api/items/${item.id}`, "DELETE");
      render();
    };

    row2.append(sign, rec, end, spacer, del);
    li.append(tick, desc, amt, row2);
    (item.paid ? done : list).append(li);
  });
  const n = done.children.length;
  $("#doneWrap").hidden = n === 0;
  $("#doneCount").textContent = "(" + n + ")";
  updateTotals();
}

async function load() {
  const s = await api("/api/state");
  items = s.items; nameA = s.name_a; nameB = s.name_b;
  $("#nameA").value = nameA; $("#nameB").value = nameB;
  updateNames();
  render();
}

$("#add").onclick = async () => {
  const item = await api("/api/items", "POST");
  items.unshift(item);
  render();
  document.querySelector("#list .desc").focus();
};

["A", "B"].forEach((k) => {
  const el = $("#name" + k);
  el.onchange = () => {
    const v = el.value.trim() || "Person " + k;
    el.value = v;
    if (k === "A") nameA = v; else nameB = v;
    api("/api/names", "PUT", { ["name_" + k.toLowerCase()]: v });
    updateNames();
  };
});

document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
load();

// ---- Push notifications (bell button) ----
const pushSupported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let pushOn = false;

function keyToBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function refreshBell() {
  let sub = null;
  if (pushSupported) {
    const reg = await navigator.serviceWorker.ready;
    sub = await reg.pushManager.getSubscription();
    if (sub && Notification.permission !== "granted") sub = null;
    if (sub) {
      storeEndpoint(sub.endpoint);
      api("/api/push/subscribe", "POST", sub.toJSON()); // keep the server's copy in step
    } else {
      storeEndpoint("");
    }
  }
  pushOn = !!sub;
  $("#push").classList.toggle("on", pushOn);
  $("#push").title = pushOn ? "Notifications on (tap to turn off)" : "Turn on notifications";
}

$("#push").onclick = async () => {
  if (!pushSupported) {
    alert("On iPhone, open this app from the Home Screen icon (Share > Add to Home Screen), then tap the bell again.");
    return;
  }
  try {
    if (pushOn) {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        await api("/api/push/unsubscribe", "POST", { endpoint: sub.endpoint });
        await sub.unsubscribe();
      }
    } else {
      // Ask first: iOS only shows the prompt while the tap is still fresh.
      const perm = await Notification.requestPermission();
      const reg = await navigator.serviceWorker.ready;
      if (perm !== "granted") {
        alert("Notifications are blocked. Allow them for this app in your device's Settings > Notifications.");
        return;
      }
      const { key } = await api("/api/push/key");
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(key) });
      storeEndpoint(sub.endpoint);
      await api("/api/push/subscribe", "POST", sub.toJSON());
    }
  } catch (e) {
    alert("Could not change notifications: " + e.message);
  }
  refreshBell();
};

if (pushSupported) {
  navigator.serviceWorker.register("/sw.js").then(refreshBell).catch(() => {});
}
