const RATE = 30;

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".slot.vacant").forEach(btn => {
    btn.addEventListener("click", () => openModal(btn.dataset.id, btn.dataset.number));
  });

  const start = document.getElementById("startTime");
  if (start) {
    const d = new Date();
    d.setSeconds(0, 0);
    d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    start.min = d.toISOString().slice(0, 16);
    if (!start.value) start.value = d.toISOString().slice(0, 16);
    updateAmount();
  }

  if (document.getElementById("slotGrid")) {
    setInterval(refreshSlots, 5000);
  }
});

function openModal(id, number) {
  const modal = document.getElementById("bookingModal");
  const form = document.getElementById("bookingForm");
  if (!modal || !form) return;

  document.getElementById("modalSlot").textContent = number;
  form.action = `/book/${id}`;
  modal.classList.remove("hidden");
  document.body.classList.add("modal-open");
}

function closeModal() {
  const modal = document.getElementById("bookingModal");
  if (!modal) return;
  modal.classList.add("hidden");
  document.body.classList.remove("modal-open");
}

function updateAmount() {
  const hoursEl = document.getElementById("hours");
  const amountEl = document.getElementById("amount");
  if (!hoursEl || !amountEl) return;

  const hours = parseFloat(hoursEl.value || 1);
  const amount = Math.round(hours * RATE * 100) / 100;
  amountEl.textContent = `₹${amount.toFixed(2)}`;
}

async function refreshSlots() {
  try {
    const res = await fetch("/api/slots", { cache: "no-store" });
    if (!res.ok) return;

    const slots = await res.json();
    const grid = document.getElementById("slotGrid");
    if (!grid) return;

    slots.forEach(s => {
      const btn = grid.querySelector(`[data-id="${s.id}"]`);
      if (!btn) return;

      btn.className = `slot ${s.status}`;
      btn.disabled = s.status === "occupied";

      const status = btn.querySelector(".slot-status");
      if (status) {
        status.textContent = s.status.charAt(0).toUpperCase() + s.status.slice(1);
      }

      // Attach handler if a slot becomes vacant after a live refresh.
      if (s.status === "vacant" && !btn.dataset.bound) {
        btn.addEventListener("click", () => openModal(btn.dataset.id, btn.dataset.number));
        btn.dataset.bound = "1";
      }
    });
  } catch (e) {
    console.log("Live update unavailable");
  }
}

window.addEventListener("click", event => {
  const modal = document.getElementById("bookingModal");
  if (modal && event.target === modal) closeModal();
});

window.addEventListener("keydown", event => {
  if (event.key === "Escape") closeModal();
});
