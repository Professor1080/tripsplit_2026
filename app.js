(() => {
  'use strict';

  const CURRENCY_SYMBOLS = {
    INR: '₹',
    USD: '$',
    EUR: '€',
    GBP: '£',
    JPY: '¥',
  };

  const MODE_META = {
    car: { label: 'Car / Cab', icon: '🚗' },
    train: { label: 'Train', icon: '🚆' },
    bus: { label: 'Bus', icon: '🚌' },
    flight: { label: 'Flight', icon: '✈️' },
    bike: { label: 'Bike / 2W', icon: '🏍️' },
    walking: { label: 'Walking', icon: '🚶' },
  };

  const CATEGORY_COLORS = {
    stay: '#1D4ED8',
    food: '#D94E28',
    transport: '#0F766E',
    activities: '#9333EA',
    shopping: '#B45309',
    other: '#57534E',
  };

  const state = {
    tripsList: [],
    currentCode: null,
    data: null,
    actorMemberId: null,
    activeTab: 'route',
    splitType: 'equal',
    eventSource: null,
  };

  // -------------------- Utilities --------------------

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatMoney(amount, currency = 'INR') {
    const sym = CURRENCY_SYMBOLS[currency] || currency + ' ';
    const num = Number(amount || 0);
    const absStr = Math.abs(num).toLocaleString('en-IN', {
      minimumFractionDigits: num % 1 === 0 ? 0 : 2,
      maximumFractionDigits: 2,
    });
    return num < 0 ? `-${sym}${absStr}` : `${sym}${absStr}`;
  }

  function showToast(message, isError = false) {
    const container = document.getElementById('toastContainer');
    const el = document.createElement('div');
    el.className = `toast${isError ? ' error' : ''}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3400);
  }

  function showError(msg) {
    const banner = document.getElementById('errorBanner');
    if (!msg) {
      banner.style.display = 'none';
      banner.innerHTML = '';
      return;
    }
    banner.innerHTML = `<span>${escapeHtml(msg)}</span> <button class="btn btn-sm btn-outline" id="recoverDemoBtn" style="margin-left:0.75rem;">Open Demo Trip (RAJ2026)</button>`;
    banner.style.display = 'block';
    const recBtn = document.getElementById('recoverDemoBtn');
    if (recBtn) {
      recBtn.addEventListener('click', () => loadTrip('RAJ2026', true));
    }
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options,
    });
    const text = await res.text();
    let json = {};
    try {
      json = text ? JSON.parse(text) : {};
    } catch {
      json = { detail: text || 'Unexpected server response' };
    }
    if (!res.ok) {
      throw new Error(json.detail || `Request failed (${res.status})`);
    }
    return json;
  }

  function getActor() {
    if (!state.data) return null;
    return state.data.members.find((m) => m.id === state.actorMemberId) || state.data.members[0] || null;
  }

  function openModal(id) {
    document.getElementById(id).style.display = 'flex';
  }

  function closeModal(id) {
    document.getElementById(id).style.display = 'none';
  }

  // -------------------- Data Loading & SSE --------------------

  function resolveInitialCode() {
    const pathMatch = window.location.pathname.match(/^\/trip\/([A-Za-z0-9_-]+)/);
    if (pathMatch) return pathMatch[1].toUpperCase();
    const params = new URLSearchParams(window.location.search);
    if (params.get('code')) return params.get('code').toUpperCase();
    if (params.get('join')) return params.get('join').toUpperCase();
    return 'RAJ2026';
  }

  async function loadTripsList() {
    try {
      const res = await apiFetch('/api/trips');
      state.tripsList = res.trips || [];
      renderTripSwitcher();
    } catch (err) {
      console.error('Failed to load trips list', err);
    }
  }

  async function loadTrip(code, pushUrl = false) {
    showError('');
    try {
      const payload = await apiFetch(`/api/trips/${encodeURIComponent(code)}`);
      state.currentCode = payload.trip.code;
      state.data = payload;

      const savedActor = localStorage.getItem(`tripsplit_actor_${state.currentCode}`);
      const validSaved = payload.members.find((m) => m.id === savedActor);
      state.actorMemberId = validSaved ? validSaved.id : (payload.members[0]?.id || null);

      if (pushUrl) {
        window.history.pushState({}, '', `/trip/${state.currentCode}`);
      }

      document.getElementById('loadingState').style.display = 'none';
      document.getElementById('tripWorkspace').style.display = 'block';

      renderAll();
      connectSSE(state.currentCode);
      loadTripsList();
    } catch (err) {
      document.getElementById('loadingState').style.display = 'none';
      showError(err.message);
    }
  }

  function connectSSE(code) {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    const syncText = document.getElementById('liveSyncText');
    const es = new EventSource(`/api/trips/${encodeURIComponent(code)}/events`);
    state.eventSource = es;

    es.onopen = () => {
      syncText.textContent = 'Live Sync';
    };

    es.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type && msg.type !== 'connected') {
          if (!state.data || msg.version > state.data.trip.version) {
            refreshSilent();
          }
        }
      } catch {
        // ignore keepalive
      }
    };

    es.onerror = () => {
      syncText.textContent = 'Reconnecting…';
    };
  }

  async function refreshSilent() {
    if (!state.currentCode) return;
    try {
      const payload = await apiFetch(`/api/trips/${encodeURIComponent(state.currentCode)}`);
      state.data = payload;
      renderAll();
    } catch {
      // silent retry on next event
    }
  }

  // -------------------- Rendering --------------------

  function renderAll() {
    if (!state.data) return;
    renderActorSwitcher();
    renderTripHero();
    renderTripSwitcher();
    renderRouteMap();
    renderStopsTimeline();
    renderExpensesList();
    renderMembersList();
    renderAnalyticsAndSettlement();
  }

  function renderActorSwitcher() {
    const wrap = document.getElementById('actorSwitcherWrap');
    const select = document.getElementById('actorSelect');
    const members = state.data.members;
    if (!members.length) {
      wrap.style.display = 'none';
      return;
    }
    wrap.style.display = 'inline-flex';
    select.innerHTML = members
      .map((m) => {
        const roleTag = m.role === 'admin' ? ' (Admin)' : '';
        const leftTag = m.status === 'left' ? ' [Left]' : '';
        return `<option value="${escapeHtml(m.id)}" ${m.id === state.actorMemberId ? 'selected' : ''}>${escapeHtml(m.name)}${roleTag}${leftTag}</option>`;
      })
      .join('');
  }

  function renderTripSwitcher() {
    const bar = document.getElementById('tripSwitcherBar');
    if (!state.tripsList.length) {
      bar.innerHTML = '';
      return;
    }
    bar.innerHTML = state.tripsList
      .map(
        (t) => `
        <button class="trip-pill ${t.code === state.currentCode ? 'active' : ''}" data-switch-code="${escapeHtml(t.code)}">
          ${escapeHtml(t.name)} <span class="mono" style="opacity:0.7;">(${escapeHtml(t.code)})</span>
        </button>`
      )
      .join('');

    bar.querySelectorAll('[data-switch-code]').forEach((btn) => {
      btn.addEventListener('click', () => {
        loadTrip(btn.dataset.switchCode, true);
      });
    });
  }

  function renderTripHero() {
    const { trip, stops, expenses, members, analytics } = state.data;
    const actor = getActor();
    const isAdmin = actor && actor.role === 'admin';
    const isClosed = trip.status === 'closed';

    const statusBadge = document.getElementById('tripStatusBadge');
    statusBadge.textContent = isClosed ? 'Closed & Settled' : 'Active Trip';
    statusBadge.className = `status-badge${isClosed ? ' closed' : ''}`;

    document.getElementById('tripCodeBadge').textContent = `CODE: ${trip.code}`;
    document.getElementById('tripTitle').textContent = trip.name;
    document.getElementById('tripMeta').textContent = `${trip.origin} → ${trip.destination} · ${trip.start_date} to ${trip.end_date} · ${trip.currency}`;

    document.getElementById('heroTotalSpend').textContent = formatMoney(analytics.total_spend, trip.currency);

    const myBalObj = analytics.member_balances.find((b) => b.member_id === state.actorMemberId);
    const myNet = myBalObj ? myBalObj.net : 0;
    const myBalEl = document.getElementById('heroMyBalance');
    myBalEl.textContent = (myNet > 0 ? '+' : '') + formatMoney(myNet, trip.currency);
    myBalEl.className = `metric-value mono ${myNet > 0 ? 'positive' : myNet < 0 ? 'negative' : ''}`;

    const toggleBtn = document.getElementById('toggleTripStatusBtn');
    toggleBtn.style.display = isAdmin ? 'inline-flex' : 'none';
    toggleBtn.textContent = isClosed ? 'Reopen Trip' : 'Close & Settle Trip';

    document.getElementById('quickAddExpenseBtn').disabled = isClosed;
    document.getElementById('addExpenseTabBtn').disabled = isClosed;
    document.getElementById('addStopEndBtn').disabled = isClosed;

    document.getElementById('tabCountStops').textContent = stops.length;
    document.getElementById('tabCountExpenses').textContent = expenses.length;
    document.getElementById('tabCountMembers').textContent = members.length;

    // Live Balance Strip
    const strip = document.getElementById('balanceStrip');
    strip.innerHTML = analytics.member_balances
      .map((b) => {
        const memberObj = members.find((m) => m.id === b.member_id);
        const color = memberObj ? memberObj.avatar_color : '#57534E';
        const cls = b.net > 0 ? 'pos' : b.net < 0 ? 'neg' : 'zero';
        const sign = b.net > 0 ? '+' : '';
        return `
          <div class="balance-chip" title="${escapeHtml(b.name)}: Paid ${formatMoney(b.paid, trip.currency)}, Share ${formatMoney(b.consumed, trip.currency)}">
            <span class="avatar-dot" style="background:${escapeHtml(color)}">${escapeHtml(b.name[0].toUpperCase())}</span>
            <span>${escapeHtml(b.name)}</span>
            <span class="balance-amt mono ${cls}">${sign}${formatMoney(b.net, trip.currency)}</span>
          </div>
        `;
      })
      .join('');
  }

  // -------------------- Animated SVG Route Map --------------------

  function renderRouteMap() {
    const container = document.getElementById('routeMapContainer');
    const stops = state.data.stops;
    if (!stops.length) {
      container.innerHTML = '<div class="empty-state">No stops added yet.</div>';
      return;
    }

    const W = 560;
    const H = 310;
    const padX = 56;
    const padY = 48;

    // Use real lat/lon if all stops have coordinates, else smooth serpentine wave
    const allHaveCoords = stops.every((s) => s.suggestions && s.suggestions.lat !== null && s.suggestions.lon !== null);
    let points = [];

    if (allHaveCoords && stops.length >= 2) {
      const lats = stops.map((s) => s.suggestions.lat);
      const lons = stops.map((s) => s.suggestions.lon);
      const minLat = Math.min(...lats);
      const maxLat = Math.max(...lats);
      const minLon = Math.min(...lons);
      const maxLon = Math.max(...lons);
      const spanLat = Math.max(maxLat - minLat, 0.4);
      const spanLon = Math.max(maxLon - minLon, 0.4);

      points = stops.map((s, idx) => {
        const x = padX + ((s.suggestions.lon - minLon) / spanLon) * (W - padX * 2);
        const y = H - padY - ((s.suggestions.lat - minLat) / spanLat) * (H - padY * 2);
        return { x, y, stop: s, idx };
      });
    } else {
      points = stops.map((s, idx) => {
        const t = stops.length === 1 ? 0.5 : idx / (stops.length - 1);
        const x = padX + t * (W - padX * 2);
        const y = H / 2 + Math.sin(idx * 1.45) * 65;
        return { x, y, stop: s, idx };
      });
    }

    // Build smooth cubic path
    let pathD = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
    for (let i = 0; i < points.length - 1; i++) {
      const p1 = points[i];
      const p2 = points[i + 1];
      const cx = (p1.x + p2.x) / 2;
      const cy = (p1.y + p2.y) / 2 - (i % 2 === 0 ? 18 : -18);
      pathD += ` Q ${cx.toFixed(1)} ${cy.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    }

    const pinsHtml = points
      .map((pt, i) => {
        const isFirst = i === 0;
        const isLast = i === points.length - 1;
        const fill = isFirst ? '#15803D' : isLast ? '#18181B' : '#D94E28';
        const labelY = pt.y > H - 60 ? pt.y - 18 : pt.y + 24;
        return `
          <g class="stop-pin-group" data-map-stop-id="${escapeHtml(pt.stop.id)}">
            <circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="15" fill="${fill}" opacity="0.14" />
            <circle class="pin-outer" cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="9.5" fill="${fill}" stroke="#FFFFFF" stroke-width="2.5" />
            <text x="${pt.x.toFixed(1)}" y="${(pt.y + 3.5).toFixed(1)}" text-anchor="middle" fill="#FFFFFF" font-size="9" font-weight="700" font-family="JetBrains Mono, monospace">${i + 1}</text>
            <text x="${pt.x.toFixed(1)}" y="${labelY.toFixed(1)}" text-anchor="middle" fill="#18181B" font-size="11.5" font-weight="700" font-family="Plus Jakarta Sans, sans-serif">${escapeHtml(pt.stop.name)}</text>
          </g>
        `;
      })
      .join('');

    const modeBadges = points
      .slice(0, -1)
      .map((pt, i) => {
        const next = points[i + 1];
        const mx = (pt.x + next.x) / 2;
        const my = (pt.y + next.y) / 2 - (i % 2 === 0 ? 9 : -9);
        const mode = pt.stop.travel_mode_to_next || 'car';
        const icon = (MODE_META[mode] || MODE_META.car).icon;
        return `
          <g>
            <circle cx="${mx.toFixed(1)}" cy="${my.toFixed(1)}" r="11" fill="#FFFFFF" stroke="#D0C5AA" stroke-width="1.2" />
            <text x="${mx.toFixed(1)}" y="${(my + 4).toFixed(1)}" text-anchor="middle" font-size="11">${icon}</text>
          </g>
        `;
      })
      .join('');

    container.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" class="route-svg" role="img" aria-label="Interactive multi-stop trip map">
        <defs>
          <path id="tripRouteCurve" d="${pathD}" />
        </defs>
        <path d="${pathD}" fill="none" stroke="#D0C5AA" stroke-width="4" stroke-linecap="round" opacity="0.45" />
        <path d="${pathD}" fill="none" stroke="#D94E28" stroke-width="2.6" stroke-linecap="round" class="route-path-draw" />
        <circle r="4.5" fill="#18181B">
          <animateMotion dur="7s" repeatCount="indefinite" rotate="auto">
            <mpath href="#tripRouteCurve" />
          </animateMotion>
        </circle>
        ${modeBadges}
        ${pinsHtml}
      </svg>
    `;

    container.querySelectorAll('[data-map-stop-id]').forEach((el) => {
      el.addEventListener('click', () => {
        const sid = el.dataset.mapStopId;
        const s = stops.find((st) => st.id === sid);
        if (s && s.suggestions) {
          showToast(`${s.name}: Try ${s.suggestions.food[0]} · Visit ${s.suggestions.places[0]}`);
        }
      });
    });
  }

  // -------------------- Route Timeline --------------------

  function renderStopsTimeline() {
    const wrap = document.getElementById('stopsTimeline');
    const stops = state.data.stops;
    const isClosed = state.data.trip.status === 'closed';

    if (!stops.length) {
      wrap.innerHTML = '<div class="empty-state">No stops planned yet.</div>';
      return;
    }

    let html = '';
    stops.forEach((s, idx) => {
      const isFirst = idx === 0;
      const isLast = idx === stops.length - 1;
      const idxClass = isFirst ? 'origin' : isLast ? 'dest' : '';
      const places = (s.suggestions?.places || []).slice(0, 2);
      const food = (s.suggestions?.food || []).slice(0, 2);

      html += `
        <div class="stop-node" data-stop-id="${escapeHtml(s.id)}">
          <div class="stop-node-head">
            <div class="stop-title-row">
              <span class="stop-index ${idxClass}">${idx + 1}</span>
              <h3 class="stop-name">${escapeHtml(s.name)}</h3>
              ${s.duration_label ? `<span class="stop-duration-tag">${escapeHtml(s.duration_label)}</span>` : ''}
            </div>
            ${
              !isClosed
                ? `<div class="stop-actions">
                    <button class="icon-btn" title="Move up" ${isFirst ? 'disabled' : ''} data-move-up="${idx}">↑</button>
                    <button class="icon-btn" title="Move down" ${isLast ? 'disabled' : ''} data-move-down="${idx}">↓</button>
                    <button class="icon-btn" title="Edit stop" data-edit-stop="${escapeHtml(s.id)}">Edit</button>
                    ${stops.length > 2 ? `<button class="icon-btn danger" title="Remove stop" data-del-stop="${escapeHtml(s.id)}">✕</button>` : ''}
                  </div>`
                : ''
            }
          </div>
          ${
            s.arrival_dt || s.departure_dt
              ? `<div class="stop-times mono">${s.arrival_dt ? `Arr: ${escapeHtml(s.arrival_dt.replace('T', ' '))}` : ''}${s.arrival_dt && s.departure_dt ? ' · ' : ''}${s.departure_dt ? `Dep: ${escapeHtml(s.departure_dt.replace('T', ' '))}` : ''}</div>`
              : ''
          }
          ${s.notes ? `<p class="stop-notes">${escapeHtml(s.notes)}</p>` : ''}
          <div class="stop-tips">
            ${places.map((p) => `<span class="tip-pill">📍 ${escapeHtml(p)}</span>`).join('')}
            ${food.map((f) => `<span class="tip-pill food">🍽️ ${escapeHtml(f)}</span>`).join('')}
          </div>
        </div>
      `;

      if (!isLast) {
        const modeOptions = Object.entries(MODE_META)
          .map(
            ([val, meta]) =>
              `<option value="${val}" ${s.travel_mode_to_next === val ? 'selected' : ''}>${meta.icon} ${meta.label}</option>`
          )
          .join('');
        const est = s.leg_to_next
          ? `${s.leg_to_next.duration_label}${s.leg_to_next.distance_km ? ` · ~${s.leg_to_next.distance_km} km` : ''}`
          : '';

        html += `
          <div class="leg-connector">
            <div class="leg-controls">
              <select class="mode-select" data-leg-stop-id="${escapeHtml(s.id)}" ${isClosed ? 'disabled' : ''}>
                ${modeOptions}
              </select>
              <span class="leg-est">${escapeHtml(est)}</span>
            </div>
            ${
              !isClosed
                ? `<button class="insert-stop-btn" data-insert-after="${idx + 1}">+ Insert Stop Here</button>`
                : ''
            }
          </div>
        `;
      }
    });

    wrap.innerHTML = html;

    // Bind events
    wrap.querySelectorAll('[data-leg-stop-id]').forEach((sel) => {
      sel.addEventListener('change', async () => {
        try {
          const payload = await apiFetch(`/api/trips/${state.currentCode}/stops/${sel.dataset.legStopId}`, {
            method: 'PATCH',
            body: JSON.stringify({ travel_mode_to_next: sel.value }),
          });
          state.data = payload;
          renderAll();
          showToast('Travel mode updated');
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    wrap.querySelectorAll('[data-insert-after]').forEach((btn) => {
      btn.addEventListener('click', () => {
        openStopModal(null, Number(btn.dataset.insertAfter));
      });
    });

    wrap.querySelectorAll('[data-edit-stop]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const s = stops.find((st) => st.id === btn.dataset.editStop);
        if (s) openStopModal(s, null);
      });
    });

    wrap.querySelectorAll('[data-del-stop]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          const payload = await apiFetch(`/api/trips/${state.currentCode}/stops/${btn.dataset.delStop}`, {
            method: 'DELETE',
          });
          state.data = payload;
          renderAll();
          showToast('Stop removed');
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    wrap.querySelectorAll('[data-move-up], [data-move-down]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const isUp = btn.hasAttribute('data-move-up');
        const idx = Number(isUp ? btn.dataset.moveUp : btn.dataset.moveDown);
        const swapIdx = isUp ? idx - 1 : idx + 1;
        const ids = stops.map((s) => s.id);
        [ids[idx], ids[swapIdx]] = [ids[swapIdx], ids[idx]];
        try {
          const payload = await apiFetch(`/api/trips/${state.currentCode}/stops/reorder`, {
            method: 'PUT',
            body: JSON.stringify({ stop_ids: ids }),
          });
          state.data = payload;
          renderAll();
          showToast('Route order updated');
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }

  // -------------------- Expenses List --------------------

  function renderExpensesList() {
    const wrap = document.getElementById('expensesList');
    const filter = document.getElementById('filterCategory').value;
    const { expenses, members, trip } = state.data;
    const membersById = Object.fromEntries(members.map((m) => [m.id, m]));
    const actor = getActor();
    const isClosed = trip.status === 'closed';

    const filtered = filter === 'all' ? expenses : expenses.filter((e) => e.category === filter);
    if (!filtered.length) {
      wrap.innerHTML = '<div class="empty-state">No expenses match this filter yet.</div>';
      return;
    }

    wrap.innerHTML = filtered
      .map((exp) => {
        const payer = membersById[exp.paid_by_member_id]?.name || 'Unknown';
        const canDelete = !isClosed && actor && (actor.role === 'admin' || exp.created_by_member_id === actor.id);
        const chips = exp.splits
          .map((sp) => {
            const mName = membersById[sp.member_id]?.name || 'Member';
            return `<span class="split-chip ${sp.admin_override ? 'override' : ''}" title="${sp.admin_override ? 'Admin Override' : ''}">${escapeHtml(mName)}: <span class="mono">${formatMoney(sp.amount, trip.currency)}</span></span>`;
          })
          .join('');

        return `
          <div class="expense-row">
            <div class="expense-main">
              <div class="expense-title-line">
                <h3 class="expense-title">${escapeHtml(exp.title)}</h3>
                <span class="cat-badge">${escapeHtml(exp.category)}</span>
                ${exp.is_fixed_upfront ? '<span class="fixed-badge">Fixed Upfront</span>' : ''}
              </div>
              <div class="expense-meta">
                Paid by <strong>${escapeHtml(payer)}</strong> · <span class="mono">${escapeHtml(exp.expense_date)}</span> · ${exp.split_type === 'exact' ? 'Exact split' : 'Equal split'}
              </div>
              <div class="split-chips">${chips}</div>
            </div>
            <div class="expense-right">
              <div class="expense-amount mono">${formatMoney(exp.amount, trip.currency)}</div>
              ${canDelete ? `<button class="icon-btn danger" data-del-exp="${escapeHtml(exp.id)}">Delete</button>` : ''}
            </div>
          </div>
        `;
      })
      .join('');

    wrap.querySelectorAll('[data-del-exp]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!actor) return;
        try {
          const payload = await apiFetch(
            `/api/trips/${state.currentCode}/expenses/${btn.dataset.delExp}?actor_member_id=${encodeURIComponent(actor.id)}`,
            { method: 'DELETE' }
          );
          state.data = payload;
          renderAll();
          showToast('Expense deleted');
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }

  // -------------------- Members List --------------------

  function renderMembersList() {
    const wrap = document.getElementById('membersList');
    const { members, trip, analytics } = state.data;
    const actor = getActor();
    const isAdmin = actor && actor.role === 'admin';

    document.getElementById('inviteCodeLarge').textContent = trip.code;
    document.getElementById('inviteUrlPreview').textContent = `${window.location.origin}/trip/${trip.code}`;

    wrap.innerHTML = members
      .map((m) => {
        const bal = analytics.member_balances.find((b) => b.member_id === m.id);
        const net = bal ? bal.net : 0;
        const isLeft = m.status === 'left';
        return `
          <div class="member-row">
            <div class="member-info">
              <span class="avatar-dot" style="background:${escapeHtml(m.avatar_color)}">${escapeHtml(m.name[0].toUpperCase())}</span>
              <div>
                <div class="member-name-row">
                  <span>${escapeHtml(m.name)}</span>
                  ${m.role === 'admin' ? '<span class="role-pill">Admin</span>' : ''}
                  ${isLeft ? '<span class="role-pill left">Left</span>' : ''}
                </div>
                <div class="member-dates mono">
                  Joined: ${escapeHtml(m.joined_at.slice(0, 10))}${m.left_at ? ` · Left: ${escapeHtml(m.left_at.slice(0, 10))}` : ''}
                </div>
              </div>
            </div>
            <div class="member-actions">
              <span class="mono balance-amt ${net > 0 ? 'pos' : net < 0 ? 'neg' : 'zero'}">${net > 0 ? '+' : ''}${formatMoney(net, trip.currency)}</span>
              ${
                isAdmin && m.id !== actor.id
                  ? `<button class="btn btn-sm btn-outline" data-toggle-left="${escapeHtml(m.id)}" data-next-status="${isLeft ? 'active' : 'left'}">${isLeft ? 'Reactivate' : 'Mark Left'}</button>`
                  : ''
              }
            </div>
          </div>
        `;
      })
      .join('');

    wrap.querySelectorAll('[data-toggle-left]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const nextStatus = btn.dataset.nextStatus;
        try {
          const payload = await apiFetch(`/api/trips/${state.currentCode}/members/${btn.dataset.toggleLeft}`, {
            method: 'PATCH',
            body: JSON.stringify({
              actor_member_id: actor.id,
              status: nextStatus,
            }),
          });
          state.data = payload;
          renderAll();
          showToast(nextStatus === 'left' ? 'Member marked as left' : 'Member reactivated');
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }

  // -------------------- Analytics & Settlement --------------------

  function renderAnalyticsAndSettlement() {
    const { trip, analytics, expenses, members } = state.data;
    const isClosed = trip.status === 'closed';
    const actor = getActor();
    const isAdmin = actor && actor.role === 'admin';
    const membersById = Object.fromEntries(members.map((m) => [m.id, m]));

    // Status Banner
    const banner = document.getElementById('settlementStatusBanner');
    banner.className = `settlement-banner${isClosed ? ' closed' : ''}`;
    banner.innerHTML = `
      <div>
        <strong>${isClosed ? 'Trip Closed — Final Settlement Ready' : 'Live Preview — Trip Still Active'}</strong>
        <div style="font-size:0.84rem; opacity:0.85;">
          ${isClosed ? 'All expenses are locked and simplified into minimum transfers.' : 'Close the trip when finished to lock expenses and finalize settlements.'}
        </div>
      </div>
      ${
        isAdmin
          ? `<button class="btn ${isClosed ? 'btn-outline' : 'btn-primary'}" id="bannerToggleCloseBtn">${isClosed ? 'Reopen Trip' : 'Close & Finalize Trip'}</button>`
          : ''
      }
    `;
    const bannerBtn = document.getElementById('bannerToggleCloseBtn');
    if (bannerBtn) {
      bannerBtn.addEventListener('click', toggleTripClosedState);
    }

    // KPI Grid
    document.getElementById('analyticsKpiGrid').innerHTML = `
      <div class="kpi-card">
        <span class="metric-label">Total Trip Cost</span>
        <div class="kpi-value">${formatMoney(analytics.total_spend, trip.currency)}</div>
      </div>
      <div class="kpi-card">
        <span class="metric-label">Per-Person Avg</span>
        <div class="kpi-value">${formatMoney(analytics.per_person_avg, trip.currency)}</div>
      </div>
      <div class="kpi-card">
        <span class="metric-label">Shared Expenses</span>
        <div class="kpi-value">${expenses.length}</div>
      </div>
      <div class="kpi-card">
        <span class="metric-label">Min Transfers</span>
        <div class="kpi-value">${analytics.settlements.length}</div>
      </div>
    `;

    // Category Donut Chart (SVG)
    const catWrap = document.getElementById('categoryChartWrap');
    const nonZeroCats = analytics.category_breakdown.filter((c) => c.amount_cents > 0);
    if (!nonZeroCats.length) {
      catWrap.innerHTML = '<div class="empty-state">Add expenses to view category breakdown.</div>';
    } else {
      const r = 58;
      const circ = 2 * Math.PI * r;
      let offset = 0;
      const circles = nonZeroCats
        .map((c) => {
          const dash = (c.percentage / 100) * circ;
          const el = `<circle cx="75" cy="75" r="${r}" fill="none" stroke="${CATEGORY_COLORS[c.category] || '#57534E'}" stroke-width="22" stroke-dasharray="${dash.toFixed(2)} ${circ.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 75 75)" />`;
          offset += dash;
          return el;
        })
        .join('');

      const legend = nonZeroCats
        .map(
          (c) => `
          <div class="cat-legend-item">
            <span><i class="cat-swatch" style="background:${CATEGORY_COLORS[c.category]}"></i>${escapeHtml(c.category.toUpperCase())}</span>
            <span class="mono">${formatMoney(c.amount, trip.currency)} (${c.percentage}%)</span>
          </div>`
        )
        .join('');

      catWrap.innerHTML = `
        <div class="donut-layout">
          <svg width="150" height="150" viewBox="0 0 150 150">
            ${circles}
            <text x="75" y="79" text-anchor="middle" font-size="12" font-weight="700" fill="#18181B" font-family="JetBrains Mono, monospace">${nonZeroCats.length} cats</text>
          </svg>
          <div class="cat-legend-list">${legend}</div>
        </div>
      `;
    }

    // Day-Wise Trend Chart (SVG Bar Chart)
    const dayWrap = document.getElementById('dayTrendChartWrap');
    const days = analytics.day_wise_trend;
    if (!days.length) {
      dayWrap.innerHTML = '<div class="empty-state">No day-wise data yet.</div>';
    } else {
      const maxAmt = Math.max(...days.map((d) => d.amount), 1);
      const W = 420;
      const H = 190;
      const barW = Math.min(44, Math.floor((W - 40) / days.length) - 10);
      const bars = days
        .map((d, idx) => {
          const x = 24 + idx * ((W - 48) / days.length);
          const barH = Math.max(8, (d.amount / maxAmt) * 120);
          const y = 148 - barH;
          return `
            <g>
              <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW}" height="${barH.toFixed(1)}" rx="6" fill="#D94E28" />
              <text x="${(x + barW / 2).toFixed(1)}" y="${(y - 6).toFixed(1)}" text-anchor="middle" font-size="10" font-weight="600" fill="#18181B" font-family="JetBrains Mono, monospace">${formatMoney(d.amount, trip.currency)}</text>
              <text x="${(x + barW / 2).toFixed(1)}" y="168" text-anchor="middle" font-size="10" fill="#57534E" font-family="JetBrains Mono, monospace">${escapeHtml(d.date.slice(5))}</text>
            </g>
          `;
        })
        .join('');
      dayWrap.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%; height:200px;">${bars}</svg>`;
    }

    // Paid vs Consumed
    const pvcWrap = document.getElementById('paidVsConsumedWrap');
    const maxPvc = Math.max(...analytics.member_balances.map((b) => Math.max(b.paid, b.consumed)), 1);
    pvcWrap.innerHTML = analytics.member_balances
      .map((b) => {
        const paidPct = (b.paid / maxPvc) * 100;
        const consPct = (b.consumed / maxPvc) * 100;
        return `
          <div class="pvc-row">
            <div class="pvc-label-row">
              <span>${escapeHtml(b.name)}</span>
              <span class="mono" style="font-size:0.78rem; color:#57534E;">Paid ${formatMoney(b.paid, trip.currency)} · Consumed ${formatMoney(b.consumed, trip.currency)}</span>
            </div>
            <div class="pvc-bars">
              <div class="pvc-bar-track"><div class="pvc-bar-fill paid" style="width:${paidPct.toFixed(1)}%"></div></div>
              <div class="pvc-bar-track"><div class="pvc-bar-fill consumed" style="width:${consPct.toFixed(1)}%"></div></div>
            </div>
          </div>
        `;
      })
      .join('');

    // Settlement Plan
    const settleWrap = document.getElementById('settlementPlanWrap');
    document.getElementById('exportCsvBtn').href = `/api/trips/${encodeURIComponent(trip.code)}/export`;

    if (!analytics.settlements.length) {
      settleWrap.innerHTML = '<div class="empty-state">All balances are settled (₹0 owed)!</div>';
    } else {
      settleWrap.innerHTML = analytics.settlements
        .map((s) => {
          const fromM = membersById[s.from_member_id];
          const toM = membersById[s.to_member_id];
          return `
            <div class="settlement-transfer">
              <div class="transfer-parties">
                <span class="avatar-dot" style="background:${escapeHtml(fromM?.avatar_color || '#57534E')}">${escapeHtml((fromM?.name || '?')[0])}</span>
                <span>${escapeHtml(fromM?.name || 'Member')}</span>
                <span class="arrow-flow">──▶</span>
                <span class="avatar-dot" style="background:${escapeHtml(toM?.avatar_color || '#15803D')}">${escapeHtml((toM?.name || '?')[0])}</span>
                <span>${escapeHtml(toM?.name || 'Member')}</span>
              </div>
              <div class="transfer-amount">${formatMoney(s.amount, trip.currency)}</div>
            </div>
          `;
        })
        .join('');
    }
  }

  // -------------------- Modals & Form Logic --------------------

  async function toggleTripClosedState() {
    const actor = getActor();
    if (!actor || actor.role !== 'admin') return;
    const nextStatus = state.data.trip.status === 'closed' ? 'active' : 'closed';
    try {
      const payload = await apiFetch(`/api/trips/${state.currentCode}`, {
        method: 'PATCH',
        body: JSON.stringify({ actor_member_id: actor.id, status: nextStatus }),
      });
      state.data = payload;
      renderAll();
      showToast(nextStatus === 'closed' ? 'Trip closed & final settlement generated!' : 'Trip reopened');
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function openStopModal(stopObj, insertIndex) {
    document.getElementById('stopModalTitle').textContent = stopObj ? 'Edit Stop' : 'Add Stop';
    document.getElementById('stopFormId').value = stopObj ? stopObj.id : '';
    document.getElementById('stopFormInsertIndex').value = insertIndex !== null && insertIndex !== undefined ? String(insertIndex) : '';
    document.getElementById('stopNameInput').value = stopObj ? stopObj.name : '';
    document.getElementById('stopArrivalInput').value = stopObj?.arrival_dt ? stopObj.arrival_dt.slice(0, 16) : '';
    document.getElementById('stopDepartureInput').value = stopObj?.departure_dt ? stopObj.departure_dt.slice(0, 16) : '';
    document.getElementById('stopDurationInput').value = stopObj?.duration_label || '';
    document.getElementById('stopModeInput').value = stopObj?.travel_mode_to_next || 'car';
    document.getElementById('stopNotesInput').value = stopObj?.notes || '';
    openModal('stopModal');
  }

  function isMemberEligibleOnDate(member, dateStr) {
    if (!dateStr) return { eligible: true, reason: null };
    const expDay = dateStr.slice(0, 10);
    const joinDay = member.joined_at.slice(0, 10);
    if (expDay < joinDay) {
      return { eligible: false, reason: `Joined ${joinDay}` };
    }
    if (member.left_at && expDay > member.left_at.slice(0, 10)) {
      return { eligible: false, reason: `Left ${member.left_at.slice(0, 10)}` };
    }
    return { eligible: true, reason: null };
  }

  function openExpenseModal() {
    const { trip, members } = state.data;
    const actor = getActor();
    document.getElementById('expTitleInput').value = '';
    document.getElementById('expAmountInput').value = '';
    document.getElementById('expCategoryInput').value = 'food';
    document.getElementById('expDateInput').value = trip.end_date || new Date().toISOString().slice(0, 10);
    document.getElementById('expFixedUpfront').checked = false;
    document.getElementById('expAdminOverrideCheck').checked = false;

    state.splitType = 'equal';
    document.querySelectorAll('.split-tab').forEach((t) => {
      t.classList.toggle('active', t.dataset.split === 'equal');
    });

    document.getElementById('expPaidBySelect').innerHTML = members
      .map((m) => `<option value="${escapeHtml(m.id)}" ${actor && m.id === actor.id ? 'selected' : ''}>${escapeHtml(m.name)}</option>`)
      .join('');

    renderExpenseParticipants();
    openModal('expenseModal');
  }

  function renderExpenseParticipants() {
    const wrap = document.getElementById('expParticipantsWrap');
    const overrideBox = document.getElementById('expAdminOverrideBox');
    const overrideCheck = document.getElementById('expAdminOverrideCheck');
    const dateVal = document.getElementById('expDateInput').value;
    const actor = getActor();
    const isAdmin = actor && actor.role === 'admin';
    const allowOverride = isAdmin && overrideCheck.checked;

    let anyIneligible = false;
    wrap.innerHTML = state.data.members
      .map((m) => {
        const { eligible, reason } = isMemberEligibleOnDate(m, dateVal);
        if (!eligible) anyIneligible = true;
        const disabled = !eligible && !allowOverride;
        const checked = eligible ? 'checked' : '';
        return `
          <div class="participant-line">
            <label class="inline-check">
              <input type="checkbox" class="exp-part-check" value="${escapeHtml(m.id)}" ${checked} ${disabled ? 'disabled' : ''} />
              <span>${escapeHtml(m.name)}</span>
              ${!eligible ? `<span class="participant-tag">${escapeHtml(reason)}</span>` : ''}
            </label>
            ${
              state.splitType === 'exact'
                ? `<input type="number" step="0.01" min="0" class="exact-amt-input" data-exact-for="${escapeHtml(m.id)}" placeholder="0.00" ${disabled ? 'disabled' : ''} />`
                : ''
            }
          </div>
        `;
      })
      .join('');

    overrideBox.style.display = isAdmin && anyIneligible ? 'block' : 'none';

    wrap.querySelectorAll('input').forEach((inp) => {
      inp.addEventListener('input', updateSplitPreview);
      inp.addEventListener('change', updateSplitPreview);
    });
    updateSplitPreview();
  }

  function updateSplitPreview() {
    const preview = document.getElementById('expSplitSummary');
    const total = Number(document.getElementById('expAmountInput').value || 0);
    const cur = state.data.trip.currency;

    if (state.splitType === 'equal') {
      const checked = Array.from(document.querySelectorAll('.exp-part-check:checked'));
      if (!checked.length || total <= 0) {
        preview.textContent = 'Enter an amount and select participants to preview split.';
        return;
      }
      const per = total / checked.length;
      preview.textContent = `Equal split among ${checked.length} member(s): ~${formatMoney(per, cur)} each (exact cent rounding applied on save)`;
    } else {
      const inputs = Array.from(document.querySelectorAll('.exact-amt-input:not(:disabled)'));
      const sum = inputs.reduce((acc, el) => acc + Number(el.value || 0), 0);
      const diff = total - sum;
      preview.textContent = `Assigned: ${formatMoney(sum, cur)} / ${formatMoney(total, cur)} (${Math.abs(diff) < 0.005 ? 'Balanced ✓' : `Remaining: ${formatMoney(diff, cur)}`})`;
    }
  }

  // -------------------- Event Bindings --------------------

  function bindGlobalEvents() {
    // Tabs
    document.querySelectorAll('.tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeTab = btn.dataset.tab;
        document.querySelectorAll('.tab-btn').forEach((b) => b.classList.toggle('active', b === btn));
        document.querySelectorAll('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${state.activeTab}`));
      });
    });

    // Actor Switcher
    document.getElementById('actorSelect').addEventListener('change', (e) => {
      state.actorMemberId = e.target.value;
      if (state.currentCode) {
        localStorage.setItem(`tripsplit_actor_${state.currentCode}`, state.actorMemberId);
      }
      renderAll();
    });

    // Modal close buttons
    document.querySelectorAll('[data-close-modal]').forEach((btn) => {
      btn.addEventListener('click', () => closeModal(btn.dataset.closeModal));
    });

    document.getElementById('openCreateModalBtn').addEventListener('click', () => {
      const today = new Date().toISOString().slice(0, 10);
      document.getElementById('createTripStart').value = today;
      document.getElementById('createTripEnd').value = today;
      openModal('createTripModal');
    });

    document.getElementById('openJoinModalBtn').addEventListener('click', () => openModal('joinTripModal'));
    document.getElementById('addStopEndBtn').addEventListener('click', () => openStopModal(null, null));
    document.getElementById('quickAddExpenseBtn').addEventListener('click', openExpenseModal);
    document.getElementById('addExpenseTabBtn').addEventListener('click', openExpenseModal);
    document.getElementById('toggleTripStatusBtn').addEventListener('click', toggleTripClosedState);
    document.getElementById('filterCategory').addEventListener('change', renderExpensesList);

    // Copy invite link / code
    const copyLink = () => {
      const url = `${window.location.origin}/trip/${state.currentCode}`;
      navigator.clipboard?.writeText(url);
      showToast(`Invite link copied: ${url}`);
    };
    document.getElementById('copyInviteBtn').addEventListener('click', copyLink);
    document.getElementById('tripCodeBadge').addEventListener('click', copyLink);
    document.getElementById('copyCodeLargeBtn').addEventListener('click', () => {
      navigator.clipboard?.writeText(state.currentCode);
      showToast(`Join code ${state.currentCode} copied!`);
    });

    // Copy Settlement Text
    document.getElementById('copySettlementBtn').addEventListener('click', () => {
      const { trip, members, analytics } = state.data;
      const byId = Object.fromEntries(members.map((m) => [m.id, m.name]));
      const lines = [
        `*${trip.name} (${trip.code}) — Settlement Plan*`,
        `Total Spend: ${formatMoney(analytics.total_spend, trip.currency)}`,
        '',
        ...analytics.settlements.map(
          (s) => `• ${byId[s.from_member_id]} pays ${byId[s.to_member_id]} ${formatMoney(s.amount, trip.currency)}`
        ),
      ];
      navigator.clipboard?.writeText(lines.join('\n'));
      showToast('Settlement summary copied!');
    });

    // Create Trip Form
    document.getElementById('createTripForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const payload = await apiFetch('/api/trips', {
          method: 'POST',
          body: JSON.stringify({
            name: document.getElementById('createTripName').value,
            origin: document.getElementById('createTripOrigin').value,
            destination: document.getElementById('createTripDest').value,
            start_date: document.getElementById('createTripStart').value,
            end_date: document.getElementById('createTripEnd').value,
            currency: document.getElementById('createTripCurrency').value,
            admin_name: document.getElementById('createTripAdmin').value,
          }),
        });
        closeModal('createTripModal');
        showError('');
        document.getElementById('loadingState').style.display = 'none';
        document.getElementById('tripWorkspace').style.display = 'block';
        state.currentCode = payload.trip.code;
        state.data = payload;
        state.actorMemberId = payload.created_member_id;
        localStorage.setItem(`tripsplit_actor_${state.currentCode}`, state.actorMemberId);
        window.history.pushState({}, '', `/trip/${state.currentCode}`);
        renderAll();
        connectSSE(state.currentCode);
        loadTripsList();
        showToast(`Created trip ${payload.trip.name} (${payload.trip.code})`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Join Trip Form
    document.getElementById('joinTripForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const code = document.getElementById('joinTripCodeInput').value.trim().toUpperCase();
      const name = document.getElementById('joinTripNameInput').value.trim();
      const joinedAt = document.getElementById('joinTripDateInput').value;
      try {
        const payload = await apiFetch(`/api/trips/${encodeURIComponent(code)}/join`, {
          method: 'POST',
          body: JSON.stringify({ name, joined_at: joinedAt || null }),
        });
        closeModal('joinTripModal');
        showError('');
        document.getElementById('loadingState').style.display = 'none';
        document.getElementById('tripWorkspace').style.display = 'block';
        state.currentCode = payload.trip.code;
        state.data = payload;
        state.actorMemberId = payload.joined_member_id;
        localStorage.setItem(`tripsplit_actor_${state.currentCode}`, state.actorMemberId);
        window.history.pushState({}, '', `/trip/${state.currentCode}`);
        renderAll();
        connectSSE(state.currentCode);
        loadTripsList();
        showToast(`Joined ${payload.trip.name} as ${name}`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Inline Add Member Form
    document.getElementById('addMemberForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = document.getElementById('newMemberName').value.trim();
      const joinedAt = document.getElementById('newMemberJoinDate').value;
      try {
        const payload = await apiFetch(`/api/trips/${state.currentCode}/join`, {
          method: 'POST',
          body: JSON.stringify({ name, joined_at: joinedAt || null }),
        });
        document.getElementById('newMemberName').value = '';
        document.getElementById('newMemberJoinDate').value = '';
        state.data = payload;
        renderAll();
        showToast(`${name} added to trip`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Stop Form
    document.getElementById('stopForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const stopId = document.getElementById('stopFormId').value;
      const insertIdxStr = document.getElementById('stopFormInsertIndex').value;
      const body = {
        name: document.getElementById('stopNameInput').value,
        arrival_dt: document.getElementById('stopArrivalInput').value,
        departure_dt: document.getElementById('stopDepartureInput').value,
        duration_label: document.getElementById('stopDurationInput').value,
        travel_mode_to_next: document.getElementById('stopModeInput').value,
        notes: document.getElementById('stopNotesInput').value,
      };
      if (!stopId && insertIdxStr !== '') {
        body.insert_index = Number(insertIdxStr);
      }
      try {
        const url = stopId
          ? `/api/trips/${state.currentCode}/stops/${stopId}`
          : `/api/trips/${state.currentCode}/stops`;
        const payload = await apiFetch(url, {
          method: stopId ? 'PATCH' : 'POST',
          body: JSON.stringify(body),
        });
        closeModal('stopModal');
        state.data = payload;
        renderAll();
        showToast(stopId ? 'Stop updated' : 'Stop added to route');
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Expense Modal Split Tabs & Live Preview
    document.querySelectorAll('.split-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        state.splitType = tab.dataset.split;
        document.querySelectorAll('.split-tab').forEach((t) => t.classList.toggle('active', t === tab));
        renderExpenseParticipants();
      });
    });

    document.getElementById('expDateInput').addEventListener('change', renderExpenseParticipants);
    document.getElementById('expAdminOverrideCheck').addEventListener('change', renderExpenseParticipants);
    document.getElementById('expAmountInput').addEventListener('input', updateSplitPreview);

    document.getElementById('expenseForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const actor = getActor();
      if (!actor) return;

      const body = {
        actor_member_id: actor.id,
        title: document.getElementById('expTitleInput').value,
        amount: Number(document.getElementById('expAmountInput').value),
        category: document.getElementById('expCategoryInput').value,
        expense_date: document.getElementById('expDateInput').value,
        paid_by_member_id: document.getElementById('expPaidBySelect').value,
        split_type: state.splitType,
        is_fixed_upfront: document.getElementById('expFixedUpfront').checked,
        allow_ineligible_override: document.getElementById('expAdminOverrideCheck').checked,
      };

      if (state.splitType === 'equal') {
        body.participant_ids = Array.from(document.querySelectorAll('.exp-part-check:checked')).map((c) => c.value);
      } else {
        const exact = {};
        document.querySelectorAll('.exact-amt-input:not(:disabled)').forEach((inp) => {
          const val = Number(inp.value || 0);
          if (val > 0) exact[inp.dataset.exactFor] = val;
        });
        body.exact_amounts = exact;
      }

      try {
        const payload = await apiFetch(`/api/trips/${state.currentCode}/expenses`, {
          method: 'POST',
          body: JSON.stringify(body),
        });
        closeModal('expenseModal');
        state.data = payload;
        renderAll();
        showToast('Expense logged & balances updated');
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  // -------------------- Init --------------------

  document.addEventListener('DOMContentLoaded', () => {
    bindGlobalEvents();
    const initialCode = resolveInitialCode();
    loadTrip(initialCode, false);
  });
})();
