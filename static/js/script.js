/**
 * SportSphere Frontend Controller
 * Connects Fixtures, Stadium Seat Selector, Digital Pass Wallet,
 * Organizer Operations, Gate Check-In, and AWS/SNS Telemetry to Flask REST APIs.
 */

const state = {
  events: [],
  bookings: [],
  notifications: [],
  activeSport: "All",
  activeStatus: "All",
  searchQuery: "",
  selectedEvent: null,
  selectedTierId: null,
};

// ---------------------------------------------------------------------------
// Shared Utilities
// ---------------------------------------------------------------------------
async function apiFetch(url, options = {}) {
  const config = {
    headers: { "Content-Type": "application/json" },
    ...options,
  };
  const response = await fetch(url, config);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatCurrency(amount) {
  return `₹${Number(amount || 0).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function statusBadgeClass(status) {
  switch (status) {
    case "On Sale":
    case "CONFIRMED":
    case "CHECKED_IN":
    case "Gates Open":
      return "badge-emerald";
    case "Selling Fast":
    case "Delayed":
      return "badge-amber";
    case "Sold Out":
    case "Cancelled":
    case "CANCELLED":
      return "badge-danger";
    default:
      return "badge-muted";
  }
}

function showToast(title, message, isError = false) {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast ${isError ? "error" : ""}`;
  toast.innerHTML = `<strong>${escapeHtml(title)}</strong><span>${escapeHtml(message)}</span>`;
  container.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 5000);
}

function generateDeterministicQrSvg(seedText) {
  // Deterministic 9x9 matrix SVG barcode/QR graphic for visual stadium passes
  const size = 9;
  let hash = 2166136261;
  for (let i = 0; i < seedText.length; i++) {
    hash ^= seedText.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  const cells = [];
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      const isCorner =
        (r < 3 && c < 3) || (r < 3 && c >= size - 3) || (r >= size - 3 && c < 3);
      hash = Math.imul(hash ^ (r * 31 + c * 17), 16777619);
      const filled = isCorner ? !(r === 1 && c === 1) : (hash & 1) === 1;
      if (filled) {
        cells.push(
          `<rect x="${c * 10 + 5}" y="${r * 10 + 5}" width="8" height="8" rx="1.5" fill="#0f172a"/>`
        );
      }
    }
  }
  return `<svg viewBox="0 0 100 100" width="88" height="88" role="img" aria-label="Digital Pass QR Code">${cells.join("")}</svg>`;
}

// ---------------------------------------------------------------------------
// Mobile Navigation
// ---------------------------------------------------------------------------
function initNavigation() {
  const toggle = document.getElementById("nav-toggle");
  const links = document.getElementById("nav-links");
  if (!toggle || !links) return;
  toggle.addEventListener("click", () => {
    const expanded = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", String(!expanded));
    links.classList.toggle("open");
  });
}

// ---------------------------------------------------------------------------
// Page 1: Events & Interactive Stadium Booking
// ---------------------------------------------------------------------------
async function loadHeroKpis() {
  const kpiEvents = document.getElementById("kpi-events");
  if (!kpiEvents) return;
  try {
    const { stats } = await apiFetch("/api/stats");
    kpiEvents.textContent = stats.total_events;
    document.getElementById("kpi-available").textContent = stats.available_seats.toLocaleString();
    document.getElementById("kpi-sold").textContent = stats.tickets_sold.toLocaleString();
    document.getElementById("kpi-notifications").textContent = stats.notifications_sent;
  } catch (err) {
    console.error("Failed to load stats:", err);
  }
}

async function loadEventsGrid() {
  const grid = document.getElementById("events-grid");
  const loading = document.getElementById("events-loading");
  const empty = document.getElementById("events-empty");
  if (!grid) return;

  loading.classList.remove("hidden");
  empty.classList.add("hidden");

  try {
    const params = new URLSearchParams();
    if (state.activeSport !== "All") params.set("sport", state.activeSport);
    if (state.activeStatus !== "All") params.set("status", state.activeStatus);
    if (state.searchQuery) params.set("q", state.searchQuery);

    const { events } = await apiFetch(`/api/events?${params.toString()}`);
    state.events = events;
    loading.classList.add("hidden");

    if (!events.length) {
      grid.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }

    grid.innerHTML = events
      .map((ev) => {
        const minPrice = Math.min(...ev.tiers.map((t) => Number(t.price)));
        const pct = ev.total_capacity
          ? Math.round((ev.available_seats / ev.total_capacity) * 100)
          : 0;
        const isSoldOut = ev.status === "Sold Out" || ev.status === "Cancelled" || ev.available_seats === 0;
        return `
          <article class="event-card" data-event-id="${escapeHtml(ev.event_id)}">
            <div class="event-card-media">
              <img src="${escapeHtml(ev.image_url)}" alt="${escapeHtml(ev.title)}" loading="lazy" />
              <div class="event-card-badges">
                <span class="badge badge-sport">${escapeHtml(ev.sport)}</span>
                <span class="badge ${statusBadgeClass(ev.status)}">${escapeHtml(ev.status)}</span>
              </div>
            </div>
            <div class="event-card-body">
              <span class="event-league">${escapeHtml(ev.league)}</span>
              <h3 class="event-card-title">${escapeHtml(ev.title)}</h3>
              <div class="event-meta-list">
                <span>&#128197; ${escapeHtml(ev.event_date)} &middot; ${escapeHtml(ev.event_time)} (Gates ${escapeHtml(ev.gates_open)})</span>
                <span>&#128205; ${escapeHtml(ev.venue)}, ${escapeHtml(ev.city)}</span>
              </div>
              <div class="inventory-bar-wrap">
                <div class="inventory-bar-labels">
                  <span>${ev.available_seats.toLocaleString()} seats left</span>
                  <span>${pct}% open</span>
                </div>
                <div class="inventory-track">
                  <div class="inventory-fill ${pct < 25 ? "low" : ""}" style="width: ${pct}%"></div>
                </div>
              </div>
              <div class="event-card-footer">
                <div class="price-from">
                  <small>From</small>
                  <strong>${formatCurrency(minPrice)}</strong>
                </div>
                <button class="btn ${isSoldOut ? "btn-secondary" : "btn-primary"} select-seats-btn"
                        data-event-id="${escapeHtml(ev.event_id)}"
                        ${isSoldOut ? "disabled" : ""}>
                  ${isSoldOut ? escapeHtml(ev.status) : "Select Seats"}
                </button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll(".select-seats-btn").forEach((btn) => {
      btn.addEventListener("click", () => openBookingModal(btn.dataset.eventId));
    });
  } catch (err) {
    loading.classList.add("hidden");
    showToast("Error loading fixtures", err.message, true);
  }
}

function selectTier(tierId) {
  if (!state.selectedEvent) return;
  const tier = state.selectedEvent.tiers.find((t) => t.tier_id === tierId);
  if (!tier || tier.available_seats <= 0) return;

  state.selectedTierId = tierId;

  document.querySelectorAll(".tier-option").forEach((el) => {
    el.classList.toggle("selected", el.dataset.tierId === tierId);
  });
  document.querySelectorAll(".bowl-zone").forEach((el) => {
    el.classList.toggle("selected", el.dataset.tier === tierId);
  });

  document.getElementById("selected-tier-summary").textContent = `${tier.name} (${formatCurrency(tier.price)})`;
  updateBookingPriceSummary();
}

function updateBookingPriceSummary() {
  if (!state.selectedEvent || !state.selectedTierId) return;
  const tier = state.selectedEvent.tiers.find((t) => t.tier_id === state.selectedTierId);
  if (!tier) return;
  const qty = Number(document.getElementById("booking-quantity").value || 1);
  const subtotal = tier.price * qty;
  const fee = subtotal * 0.05;
  const total = subtotal + fee;

  document.getElementById("summary-subtotal").textContent = formatCurrency(subtotal);
  document.getElementById("summary-fee").textContent = formatCurrency(fee);
  document.getElementById("summary-total").textContent = formatCurrency(total);
}

function openBookingModal(eventId) {
  const ev = state.events.find((item) => item.event_id === eventId);
  if (!ev) return;
  state.selectedEvent = ev;

  document.getElementById("booking-form-view").classList.remove("hidden");
  document.getElementById("booking-success-view").classList.add("hidden");
  document.getElementById("booking-error").classList.add("hidden");

  document.getElementById("modal-event-sport").textContent = ev.sport;
  document.getElementById("modal-event-title").textContent = ev.title;
  document.getElementById("modal-event-meta").textContent =
    `${ev.venue}, ${ev.city} · ${ev.event_date} at ${ev.event_time} (Gates ${ev.gates_open})`;

  const tierList = document.getElementById("modal-tier-list");
  tierList.innerHTML = ev.tiers
    .map(
      (t) => `
      <button type="button" class="tier-option" data-tier-id="${escapeHtml(t.tier_id)}" ${t.available_seats <= 0 ? "disabled" : ""}>
        <div>
          <strong>${escapeHtml(t.name)}</strong>
          <small>${escapeHtml(t.section)} &middot; ${t.available_seats} left</small>
        </div>
        <div class="tier-price">
          ${formatCurrency(t.price)}
          <span>per seat</span>
        </div>
      </button>
    `
    )
    .join("");

  tierList.querySelectorAll(".tier-option").forEach((btn) => {
    btn.addEventListener("click", () => selectTier(btn.dataset.tierId));
  });

  const firstAvailable = ev.tiers.find((t) => t.available_seats > 0);
  if (firstAvailable) {
    selectTier(firstAvailable.tier_id);
  }

  document.getElementById("booking-modal").classList.remove("hidden");
}

function closeBookingModal() {
  document.getElementById("booking-modal").classList.add("hidden");
}

function renderPassCardMarkup(bk, includeActions = true) {
  const qrSvg = generateDeterministicQrSvg(bk.pass_code || bk.booking_id);
  const canCheckIn = bk.booking_status === "CONFIRMED";
  const canCancel = bk.booking_status === "CONFIRMED";

  return `
    <article class="pass-card" data-booking-id="${escapeHtml(bk.booking_id)}">
      <div class="pass-card-top">
        <div>
          <span class="badge ${statusBadgeClass(bk.booking_status)}">${escapeHtml(bk.booking_status)}</span>
          <h3>${escapeHtml(bk.event_title)}</h3>
        </div>
        <code>${escapeHtml(bk.booking_id)}</code>
      </div>
      <div class="pass-card-body">
        <div class="pass-details">
          <div><span>Spectator</span><strong>${escapeHtml(bk.fan_name)}</strong></div>
          <div><span>Tier &amp; Section</span><strong>${escapeHtml(bk.tier_name)} (${escapeHtml(bk.section)})</strong></div>
          <div><span>Seats (${bk.quantity})</span><strong>${escapeHtml((bk.seat_numbers || []).join(", "))}</strong></div>
          <div><span>Venue</span><strong>${escapeHtml(bk.venue)}</strong></div>
          <div><span>Match Time</span><strong>${escapeHtml(bk.event_date)} &middot; ${escapeHtml(bk.event_time)}</strong></div>
          <div><span>Total Paid</span><strong>${formatCurrency(bk.total_amount)}</strong></div>
        </div>
        <div class="pass-qr-box">
          ${qrSvg}
          <code>${escapeHtml(bk.pass_code)}</code>
        </div>
      </div>
      ${
        includeActions
          ? `
        <div class="pass-card-actions">
          <button type="button" class="btn btn-secondary btn-sm view-pass-btn" data-booking-id="${escapeHtml(bk.booking_id)}">Inspect Pass</button>
          ${
            canCheckIn
              ? `<button type="button" class="btn btn-primary btn-sm checkin-pass-btn" data-booking-id="${escapeHtml(bk.booking_id)}">Gate Check-In</button>`
              : ""
          }
          ${
            canCancel
              ? `<button type="button" class="btn btn-danger btn-sm cancel-pass-btn" data-booking-id="${escapeHtml(bk.booking_id)}">Cancel &amp; Release</button>`
              : ""
          }
        </div>
      `
          : ""
      }
    </article>
  `;
}

function initEventsPage() {
  loadHeroKpis();
  loadEventsGrid();

  document.querySelectorAll("#sport-filter-bar .filter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll("#sport-filter-bar .filter-chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.activeSport = chip.dataset.sport;
      loadEventsGrid();
    });
  });

  const searchInput = document.getElementById("event-search-input");
  let debounceTimer;
  searchInput.addEventListener("input", () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      state.searchQuery = searchInput.value.trim();
      loadEventsGrid();
    }, 220);
  });

  document.getElementById("event-status-filter").addEventListener("change", (e) => {
    state.activeStatus = e.target.value;
    loadEventsGrid();
  });

  document.getElementById("reset-filters-btn").addEventListener("click", () => {
    state.activeSport = "All";
    state.activeStatus = "All";
    state.searchQuery = "";
    searchInput.value = "";
    document.getElementById("event-status-filter").value = "All";
    document.querySelectorAll("#sport-filter-bar .filter-chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.sport === "All");
    });
    loadEventsGrid();
  });

  document.querySelectorAll("#stadium-bowl-svg .bowl-zone").forEach((zone) => {
    zone.addEventListener("click", () => selectTier(zone.dataset.tier));
  });

  document.getElementById("booking-quantity").addEventListener("change", updateBookingPriceSummary);
  document.getElementById("close-booking-modal").addEventListener("click", closeBookingModal);
  document.getElementById("cancel-booking-modal-btn").addEventListener("click", closeBookingModal);
  document.getElementById("done-booking-btn").addEventListener("click", closeBookingModal);

  document.getElementById("booking-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("booking-error");
    errBox.classList.add("hidden");

    const submitBtn = document.getElementById("confirm-booking-btn");
    submitBtn.disabled = true;
    submitBtn.textContent = "Reserving Seats...";

    try {
      const payload = {
        event_id: state.selectedEvent.event_id,
        tier_id: state.selectedTierId,
        fan_name: document.getElementById("booking-fan-name").value.trim(),
        fan_email: document.getElementById("booking-fan-email").value.trim(),
        fan_phone: document.getElementById("booking-fan-phone").value.trim(),
        quantity: Number(document.getElementById("booking-quantity").value),
      };
      const result = await apiFetch("/api/bookings", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      document.getElementById("booking-form-view").classList.add("hidden");
      document.getElementById("booking-success-view").classList.remove("hidden");
      document.getElementById("confirm-sns-meta").textContent =
        `Booking ${result.booking.booking_id} confirmed · SNS ${result.notification.channel} (${result.notification.sns_message_id})`;
      document.getElementById("confirmed-pass-preview").innerHTML = renderPassCardMarkup(result.booking, false);

      showToast(
        "Booking Confirmed & SNS Sent",
        `${result.booking.quantity}x ${result.booking.tier_name} (${result.booking.booking_id})`
      );
      document.getElementById("booking-form").reset();
      loadHeroKpis();
      loadEventsGrid();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Confirm & Issue Pass";
    }
  });
}

// ---------------------------------------------------------------------------
// Page 2: My Passes & Bookings Wallet
// ---------------------------------------------------------------------------
async function loadTicketsWallet() {
  const listEl = document.getElementById("tickets-list");
  const loading = document.getElementById("tickets-loading");
  const empty = document.getElementById("tickets-empty");
  if (!listEl) return;

  loading.classList.remove("hidden");
  empty.classList.add("hidden");

  const q = document.getElementById("ticket-search-input").value.trim();
  const status = document.getElementById("ticket-status-filter").value;
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (status && status !== "ALL") params.set("status", status);

  try {
    const { bookings } = await apiFetch(`/api/bookings?${params.toString()}`);
    state.bookings = bookings;
    loading.classList.add("hidden");

    if (!bookings.length) {
      listEl.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }

    listEl.innerHTML = bookings.map((bk) => renderPassCardMarkup(bk, true)).join("");

    listEl.querySelectorAll(".view-pass-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const bk = state.bookings.find((b) => b.booking_id === btn.dataset.bookingId);
        if (!bk) return;
        document.getElementById("pass-modal-body").innerHTML = renderPassCardMarkup(bk, false);
        document.getElementById("pass-modal").classList.remove("hidden");
      });
    });

    listEl.querySelectorAll(".checkin-pass-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiFetch(`/api/bookings/${encodeURIComponent(btn.dataset.bookingId)}/checkin`, {
            method: "POST",
          });
          showToast(
            "Gate Check-In Verified",
            `${res.booking.booking_id} admitted · SNS ${res.notification.sns_message_id}`
          );
          loadTicketsWallet();
        } catch (err) {
          showToast("Check-In Failed", err.message, true);
        }
      });
    });

    listEl.querySelectorAll(".cancel-pass-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.bookingId;
        if (!confirm(`Cancel booking ${id} and release seats back to live stadium inventory?`)) return;
        try {
          const res = await apiFetch(`/api/bookings/${encodeURIComponent(id)}/cancel`, {
            method: "POST",
          });
          showToast(
            "Booking Cancelled & SNS Sent",
            `${res.booking.quantity} seat(s) returned to ${res.booking.event_title}.`
          );
          loadTicketsWallet();
        } catch (err) {
          showToast("Cancellation Error", err.message, true);
        }
      });
    });
  } catch (err) {
    loading.classList.add("hidden");
    showToast("Error loading passes", err.message, true);
  }
}

function initTicketsPage() {
  loadTicketsWallet();
  const searchInput = document.getElementById("ticket-search-input");
  let timer;
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(loadTicketsWallet, 220);
  });
  document.getElementById("ticket-status-filter").addEventListener("change", loadTicketsWallet);
  document.getElementById("refresh-tickets-btn").addEventListener("click", loadTicketsWallet);

  const closePassModal = () => document.getElementById("pass-modal").classList.add("hidden");
  document.getElementById("close-pass-modal").addEventListener("click", closePassModal);
  document.getElementById("done-pass-btn").addEventListener("click", closePassModal);
  document.getElementById("print-pass-btn").addEventListener("click", () => window.print());
}

// ---------------------------------------------------------------------------
// Page 3: Organizer Command Console
// ---------------------------------------------------------------------------
async function loadOrganizerEvents() {
  const tbody = document.getElementById("organizer-events-tbody");
  if (!tbody) return;

  try {
    const { events } = await apiFetch("/api/events");
    state.events = events;

    const bcSelect = document.getElementById("bc-event");
    if (bcSelect) {
      bcSelect.innerHTML =
        `<option value="">All Stadium Venues</option>` +
        events
          .map((e) => `<option value="${escapeHtml(e.event_id)}">${escapeHtml(e.title)}</option>`)
          .join("");
    }

    tbody.innerHTML = events
      .map((ev) => {
        const sold = ev.total_capacity - ev.available_seats;
        return `
          <tr>
            <td>
              <strong>${escapeHtml(ev.title)}</strong>
              <span class="table-sub">${escapeHtml(ev.sport)} &middot; ${escapeHtml(ev.league)} &middot; <code>${escapeHtml(ev.event_id)}</code></span>
            </td>
            <td>
              ${escapeHtml(ev.venue)}, ${escapeHtml(ev.city)}
              <span class="table-sub">${escapeHtml(ev.event_date)} &middot; ${escapeHtml(ev.event_time)}</span>
            </td>
            <td>
              <strong>${ev.available_seats.toLocaleString()}</strong> / ${ev.total_capacity.toLocaleString()}
              <span class="table-sub">${sold.toLocaleString()} booked</span>
            </td>
            <td>
              <select class="select select-sm inline-status-select" data-event-id="${escapeHtml(ev.event_id)}">
                ${["On Sale", "Selling Fast", "Gates Open", "Delayed", "Sold Out", "Completed", "Cancelled"]
                  .map(
                    (s) =>
                      `<option value="${s}" ${ev.status === s ? "selected" : ""}>${s}</option>`
                  )
                  .join("")}
              </select>
            </td>
            <td>
              <div class="table-actions">
                <button type="button" class="btn btn-secondary btn-sm edit-event-btn" data-event-id="${escapeHtml(ev.event_id)}">Edit</button>
                <button type="button" class="btn btn-danger btn-sm delete-event-btn" data-event-id="${escapeHtml(ev.event_id)}">Delete</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".inline-status-select").forEach((sel) => {
      sel.addEventListener("change", async () => {
        try {
          const res = await apiFetch(`/api/events/${encodeURIComponent(sel.dataset.eventId)}`, {
            method: "PUT",
            body: JSON.stringify({ status: sel.value }),
          });
          showToast(
            "Match Status Updated",
            `${res.event.title} is now '${res.event.status}'${res.notification ? " · SNS Alert Sent" : ""}`
          );
          loadOrganizerEvents();
        } catch (err) {
          showToast("Status Update Failed", err.message, true);
          loadOrganizerEvents();
        }
      });
    });

    tbody.querySelectorAll(".edit-event-btn").forEach((btn) => {
      btn.addEventListener("click", () => populateEditEventForm(btn.dataset.eventId));
    });

    tbody.querySelectorAll(".delete-event-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.eventId;
        if (!confirm(`Delete event ${id}? Events with active confirmed bookings cannot be deleted.`)) return;
        try {
          await apiFetch(`/api/events/${encodeURIComponent(id)}`, { method: "DELETE" });
          showToast("Event Deleted", `Event ${id} was removed from active fixtures.`);
          loadOrganizerEvents();
        } catch (err) {
          showToast("Delete Blocked", err.message, true);
        }
      });
    });
  } catch (err) {
    showToast("Failed to load organizer events", err.message, true);
  }
}

function populateEditEventForm(eventId) {
  const ev = state.events.find((item) => item.event_id === eventId);
  if (!ev) return;

  document.getElementById("edit-event-id").value = ev.event_id;
  document.getElementById("event-form-heading").textContent = `Edit Event (${ev.event_id})`;
  document.getElementById("cancel-edit-event-btn").classList.remove("hidden");
  document.getElementById("save-event-btn").textContent = "Update Event & Notify SNS";

  document.getElementById("ev-title").value = ev.title;
  document.getElementById("ev-sport").value = ev.sport;
  document.getElementById("ev-league").value = ev.league;
  document.getElementById("ev-home").value = ev.home_team;
  document.getElementById("ev-away").value = ev.away_team;
  document.getElementById("ev-venue").value = ev.venue;
  document.getElementById("ev-city").value = ev.city;
  document.getElementById("ev-date").value = ev.event_date;
  document.getElementById("ev-time").value = ev.event_time;
  document.getElementById("ev-gates").value = ev.gates_open || "17:30";
  document.getElementById("ev-status").value = ev.status;
  document.getElementById("ev-description").value = ev.description || "";

  const vipTier = ev.tiers.find((t) => t.tier_id === "vip_box");
  const genTier = ev.tiers.find((t) => t.tier_id === "general_stand");
  if (vipTier) document.getElementById("ev-vip-price").value = vipTier.price;
  if (genTier) {
    document.getElementById("ev-general-price").value = genTier.price;
    document.getElementById("ev-total-seats").value = genTier.total_seats;
  }

  document.getElementById("create-event-card").scrollIntoView({ behavior: "smooth" });
}

function resetOrganizerForm() {
  document.getElementById("organizer-event-form").reset();
  document.getElementById("edit-event-id").value = "";
  document.getElementById("event-form-heading").textContent = "Publish New Sports Event";
  document.getElementById("cancel-edit-event-btn").classList.add("hidden");
  document.getElementById("save-event-btn").textContent = "Publish Event & Notify SNS";
  document.getElementById("organizer-form-error").classList.add("hidden");
}

function initOrganizerPage() {
  loadOrganizerEvents();

  const dateInput = document.getElementById("ev-date");
  if (dateInput && !dateInput.value) {
    const nextWeek = new Date(Date.now() + 7 * 86400000).toISOString().split("T")[0];
    dateInput.value = nextWeek;
  }

  document.getElementById("refresh-org-events-btn").addEventListener("click", loadOrganizerEvents);
  document.getElementById("scroll-to-create-btn").addEventListener("click", () => {
    resetOrganizerForm();
    document.getElementById("create-event-card").scrollIntoView({ behavior: "smooth" });
  });
  document.getElementById("cancel-edit-event-btn").addEventListener("click", resetOrganizerForm);

  document.getElementById("organizer-event-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("organizer-form-error");
    errBox.classList.add("hidden");

    const editId = document.getElementById("edit-event-id").value.trim();
    const genPrice = Number(document.getElementById("ev-general-price").value || 799);
    const vipPrice = Number(document.getElementById("ev-vip-price").value || 4999);
    const genCap = Number(document.getElementById("ev-total-seats").value || 1500);

    const payload = {
      title: document.getElementById("ev-title").value.trim(),
      sport: document.getElementById("ev-sport").value,
      league: document.getElementById("ev-league").value.trim(),
      home_team: document.getElementById("ev-home").value.trim(),
      away_team: document.getElementById("ev-away").value.trim(),
      venue: document.getElementById("ev-venue").value.trim(),
      city: document.getElementById("ev-city").value.trim(),
      event_date: document.getElementById("ev-date").value,
      event_time: document.getElementById("ev-time").value,
      gates_open: document.getElementById("ev-gates").value,
      status: document.getElementById("ev-status").value,
      description: document.getElementById("ev-description").value.trim(),
    };

    if (!editId) {
      payload.tiers = [
        {
          tier_id: "vip_box",
          name: "VIP Hospitality Lounge",
          section: "Executive Box",
          price: vipPrice,
          total_seats: Math.max(40, Math.round(genCap * 0.08)),
        },
        {
          tier_id: "club_pavilion",
          name: "Club Pavilion",
          section: "Lower West Stand",
          price: Math.round(vipPrice * 0.52),
          total_seats: Math.max(120, Math.round(genCap * 0.25)),
        },
        {
          tier_id: "lower_sideline",
          name: "Lower Bowl Sideline",
          section: "East Touchline",
          price: Math.round(genPrice * 1.85),
          total_seats: Math.max(300, Math.round(genCap * 0.55)),
        },
        {
          tier_id: "general_stand",
          name: "General Supporters Stand",
          section: "North & South Curves",
          price: genPrice,
          total_seats: genCap,
        },
      ];
    }

    try {
      const url = editId ? `/api/events/${encodeURIComponent(editId)}` : "/api/events";
      const method = editId ? "PUT" : "POST";
      const res = await apiFetch(url, { method, body: JSON.stringify(payload) });

      showToast(
        editId ? "Event Updated" : "Event Published & SNS Notified",
        `${res.event.title} (${res.event.event_id})`
      );
      resetOrganizerForm();
      loadOrganizerEvents();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });

  // Gate Turnstile Check-In Scanner
  document.getElementById("checkin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = document.getElementById("checkin-code-input").value.trim();
    const resultBox = document.getElementById("checkin-result");
    resultBox.className = "checkin-result";

    try {
      const res = await apiFetch(`/api/bookings/${encodeURIComponent(code)}/checkin`, {
        method: "POST",
      });
      resultBox.classList.add("success");
      resultBox.innerHTML = `
        <strong>Entry Approved: ${escapeHtml(res.booking.fan_name)}</strong><br/>
        ${res.booking.quantity}x ${escapeHtml(res.booking.tier_name)} (${escapeHtml(res.booking.seat_numbers.join(", "))}) &middot; SNS: <code>${escapeHtml(res.notification.sns_message_id)}</code>
      `;
      resultBox.classList.remove("hidden");
      showToast("Gate Check-In Verified", `${res.booking.booking_id} admitted.`);
      document.getElementById("checkin-code-input").value = "";
    } catch (err) {
      resultBox.classList.add("error");
      resultBox.textContent = err.message;
      resultBox.classList.remove("hidden");
    }
  });

  // SNS Matchday Broadcast Modal
  const bcModal = document.getElementById("broadcast-modal");
  const openBc = () => bcModal.classList.remove("hidden");
  const closeBc = () => bcModal.classList.add("hidden");

  document.getElementById("open-broadcast-modal-btn").addEventListener("click", openBc);
  document.getElementById("close-broadcast-modal").addEventListener("click", closeBc);
  document.getElementById("cancel-broadcast-btn").addEventListener("click", closeBc);

  document.getElementById("broadcast-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("broadcast-error");
    errBox.classList.add("hidden");

    try {
      const res = await apiFetch("/api/notifications/broadcast", {
        method: "POST",
        body: JSON.stringify({
          event_id: document.getElementById("bc-event").value,
          notification_type: document.getElementById("bc-type").value,
          subject: document.getElementById("bc-subject").value.trim(),
          message: document.getElementById("bc-message").value.trim(),
        }),
      });
      showToast(
        "SNS Broadcast Published",
        `MessageId: ${res.notification.sns_message_id}`
      );
      document.getElementById("broadcast-form").reset();
      closeBc();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });
}

// ---------------------------------------------------------------------------
// Page 4: AWS Cloud Telemetry & SNS Notification Stream
// ---------------------------------------------------------------------------
async function loadSnsFeed() {
  const feedEl = document.getElementById("sns-feed-list");
  if (!feedEl) return;

  const typeFilter = document.getElementById("sns-type-filter").value;
  const params = new URLSearchParams();
  if (typeFilter && typeFilter !== "ALL") params.set("type", typeFilter);

  try {
    const { notifications } = await apiFetch(`/api/notifications?${params.toString()}`);
    if (!notifications.length) {
      feedEl.innerHTML = `<div class="empty-state"><p>No SNS notifications recorded for this filter yet.</p></div>`;
      return;
    }

    feedEl.innerHTML = notifications
      .map(
        (n) => `
      <div class="sns-item">
        <div class="sns-item-head">
          <div>
            <span class="badge badge-blue">${escapeHtml(n.notification_type)}</span>
            <strong>${escapeHtml(n.subject)}</strong>
          </div>
          <span class="badge ${n.channel === "SNS_AWS" ? "badge-emerald" : "badge-amber"}">${escapeHtml(n.delivery_status)}</span>
        </div>
        <p>${escapeHtml(n.message)}</p>
        <div class="sns-item-meta">
          <span>MsgId: ${escapeHtml(n.sns_message_id)}</span>
          <span>Recipient: ${escapeHtml(n.recipient)}</span>
          <span>Channel: ${escapeHtml(n.channel)}</span>
          <span>Time: ${escapeHtml(n.created_at)}</span>
        </div>
      </div>
    `
      )
      .join("");
  } catch (err) {
    showToast("Failed to load SNS feed", err.message, true);
  }
}

function initCloudPage() {
  loadSnsFeed();
  document.getElementById("sns-type-filter").addEventListener("change", loadSnsFeed);
  document.getElementById("refresh-cloud-btn").addEventListener("click", loadSnsFeed);

  const resetBtn = document.getElementById("reset-demo-btn");
  if (resetBtn) {
    resetBtn.addEventListener("click", async () => {
      if (!confirm("Restore local demo_data.json back to initial SportSphere fixtures and bookings?")) return;
      try {
        const res = await apiFetch("/api/demo/reset", { method: "POST" });
        showToast("Demo Data Restored", res.message);
        loadSnsFeed();
      } catch (err) {
        showToast("Reset Failed", err.message, true);
      }
    });
  }
}

// ---------------------------------------------------------------------------
// Bootstrapper
// ---------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
  initNavigation();
  const page = document.body.dataset.page;
  if (page === "events") initEventsPage();
  else if (page === "tickets") initTicketsPage();
  else if (page === "organizer") initOrganizerPage();
  else if (page === "cloud") initCloudPage();
});
