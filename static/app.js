const $ = (s) => document.querySelector(s);
let items = [], nameA = "Person A", nameB = "Person B";

const api = (url, method = "GET", body) =>
  fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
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
