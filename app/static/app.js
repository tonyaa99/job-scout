(() => {
  const LABELS = { new: "New", applied: "Applied", not_interested: "Not interested" };
  const toastEl = document.getElementById("toast");
  let toastTimer;

  function toast(html, ms = 5000) {
    toastEl.innerHTML = html;
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toastEl.hidden = true), ms);
  }

  function updateCounts(counts) {
    for (const [k, v] of Object.entries(counts || {})) {
      const el = document.querySelector(`[data-count="${k}"]`);
      if (el) el.textContent = v;
    }
  }

  function updateEmpty() {
    const list = document.querySelector(".job-list");
    const empty = document.querySelector(".empty");
    if (list && empty) empty.hidden = list.children.length > 0;
  }

  async function setStatus(id, status) {
    const r = await fetch(`/api/job/${id}/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status }),
    });
    if (!r.ok) throw new Error(await r.text());
    const data = await r.json();
    updateCounts(data.counts);
    return data;
  }

  // Status buttons (list cards and detail page)
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-status]");
    if (!btn) return;
    e.preventDefault();
    const id = btn.dataset.job;
    const status = btn.dataset.status;
    const card = btn.closest(".job-card");
    const prev = card ? card.dataset.view : null;
    btn.disabled = true;
    try {
      await setStatus(id, status);
    } catch (err) {
      btn.disabled = false;
      toast("Could not update the job. Is the server running?");
      return;
    }
    if (card) {
      // Remove the card from this list; keep a copy for Undo.
      const parent = card.parentNode;
      const next = card.nextSibling;
      card.classList.add("leaving");
      setTimeout(() => { card.remove(); updateEmpty(); }, 250);
      toast(`Moved to <b>${LABELS[status]}</b> <button type="button" id="undo">Undo</button>`);
      document.getElementById("undo").onclick = async () => {
        await setStatus(id, prev);
        card.classList.remove("leaving");
        btn.disabled = false;
        parent.insertBefore(card, next && next.parentNode === parent ? next : null);
        updateEmpty();
        toastEl.hidden = true;
      };
    } else {
      location.reload();
    }
  });

  // Scan control
  const statusEl = document.getElementById("scan-status");
  const refreshBtn = document.getElementById("refresh-btn");

  async function poll(wasRunning) {
    let s;
    try {
      s = await (await fetch("/api/scan-status")).json();
    } catch {
      return setTimeout(() => poll(wasRunning), 4000);
    }
    if (s.running) {
      statusEl.textContent = s.progress || "Scanning…";
      refreshBtn.disabled = true;
      setTimeout(() => poll(true), 2000);
      return;
    }
    refreshBtn.disabled = false;
    statusEl.textContent = `Last scan: ${s.last_finished_text}` + (s.errors ? ` · ⚠ ${s.errors} error(s)` : "");
    if (wasRunning) {
      if (s.new_found > 0 || location.pathname === "/settings") {
        location.reload();
      } else {
        toast("Scan finished, no new postings.");
      }
    }
  }

  refreshBtn.addEventListener("click", async () => {
    refreshBtn.disabled = true;
    statusEl.textContent = "Scanning…";
    await fetch("/api/scan", { method: "POST" });
    poll(true);
  });

  if (statusEl.dataset.running === "true") poll(true);
})();

// Notes: toggle the inline edit form.
document.addEventListener("click", (e) => {
  const edit = e.target.closest("[data-edit-note]");
  if (edit) {
    const li = document.getElementById(`note-${edit.dataset.editNote}`);
    li.querySelector(".note-body").hidden = true;
    li.querySelector(".note-edit").hidden = false;
    li.querySelector(".note-edit textarea").focus();
    return;
  }
  const cancel = e.target.closest("[data-cancel-edit]");
  if (cancel) {
    const li = cancel.closest(".note");
    li.querySelector(".note-body").hidden = false;
    li.querySelector(".note-edit").hidden = true;
  }
});

// Applied list: change the stage straight from the card.
document.addEventListener("change", async (e) => {
  const sel = e.target.closest("select[data-progress-job]");
  if (!sel) return;
  const prev = sel.dataset.prev || [...sel.options].find((o) => o.defaultSelected)?.value;
  sel.disabled = true;
  try {
    const r = await fetch(`/api/job/${sel.dataset.progressJob}/progress`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ progress: sel.value }),
    });
    if (!r.ok) throw new Error(await r.text());
    const data = await r.json();
    sel.className = sel.className.replace(/\bstage-(?!inline\b)[a-z_]+/g, "").trim() + ` stage-${sel.value}`;
    sel.dataset.prev = sel.value;
    const t = document.getElementById("toast");
    t.innerHTML = `Stage saved: <b>${data.label}</b>`;
    t.hidden = false;
    clearTimeout(window.__stageToast);
    window.__stageToast = setTimeout(() => (t.hidden = true), 2500);
  } catch (err) {
    sel.value = prev;
    alert("Could not save the stage. Is the site still running?");
  } finally {
    sel.disabled = false;
  }
});

// Add-job form: 'Applied on' and 'Stage' only matter when "I already applied" is chosen.
(() => {
  const radios = document.querySelectorAll('input[name="status"]');
  if (!radios.length) return;
  const sync = () => {
    const applied = document.querySelector('input[name="status"]:checked')?.value !== "new";
    document.querySelectorAll("[data-applied-only]").forEach((el) => (el.hidden = !applied));
  };
  radios.forEach((r) => r.addEventListener("change", sync));
  sync();
})();

// Delete expired / self-added jobs. Jobs you applied to need two confirmations.
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-delete-job]");
  if (!btn) return;
  e.preventDefault();
  const id = btn.dataset.deleteJob;
  const title = btn.dataset.title;
  const applied = btn.dataset.applied === "1";
  const notes = parseInt(btn.dataset.notes || "0", 10);

  if (!confirm(`Delete this job?\n\n${title}\n\nIt will be removed from the app permanently.`)) return;
  if (applied) {
    const lost = notes ? `its application stage and ${notes} note${notes === 1 ? "" : "s"}` : "its application stage";
    if (!confirm(`⚠ Second confirmation\n\nYou APPLIED to this job. Deleting it also permanently deletes ${lost}.\n\nAre you sure you want to delete it?`)) return;
  }
  btn.disabled = true;
  const r = await fetch(`/api/job/${id}/delete`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm_applied: applied }),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok || !data.ok) {
    btn.disabled = false;
    alert(data.error || "Could not delete the job.");
    return;
  }
  const card = btn.closest(".job-card");
  if (card) {
    card.classList.add("leaving");
    setTimeout(() => { card.remove(); location.reload(); }, 250);
  } else {
    location.href = data.redirect || "/";
  }
});

// Bulk delete of expired jobs (New and Not interested pages only).
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-delete-expired]");
  if (!btn) return;
  const n = btn.dataset.count;
  if (!confirm(`Delete all ${n} expired job(s) on this page?\n\nThey were removed from the company websites and will be deleted from the app permanently.`)) return;
  btn.disabled = true;
  const r = await fetch("/api/delete-expired", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: btn.dataset.deleteExpired }),
  });
  if (!r.ok) { btn.disabled = false; alert("Could not delete the expired jobs."); return; }
  location.reload();
});
