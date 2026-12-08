const DEFAULT_BASE_URL = "https://smarthire-ai-sigma.vercel.app";

const els = {
  loginView: document.getElementById("loginView"),
  mainView: document.getElementById("mainView"),
  logoutBtn: document.getElementById("logoutBtn"),
  loginForm: document.getElementById("loginForm"),
  emailInput: document.getElementById("emailInput"),
  passwordInput: document.getElementById("passwordInput"),
  apiBaseInput: document.getElementById("apiBaseInput"),
  loginBtn: document.getElementById("loginBtn"),
  loginError: document.getElementById("loginError"),
  resumeSelect: document.getElementById("resumeSelect"),
  matchBtn: document.getElementById("matchBtn"),
  statusMsg: document.getElementById("statusMsg"),
  resultCard: document.getElementById("resultCard"),
  jobTitleEl: document.getElementById("jobTitleEl"),
  jobCompanyEl: document.getElementById("jobCompanyEl"),
  scoreBadge: document.getElementById("scoreBadge"),
  missingChips: document.getElementById("missingChips"),
  trackBtn: document.getElementById("trackBtn"),
  openAppBtn: document.getElementById("openAppBtn"),
  mainError: document.getElementById("mainError"),
};

let state = {
  baseUrl: DEFAULT_BASE_URL,
  accessToken: null,
  lastJob: null,
  lastScore: null,
  lastTabUrl: "",
};

async function apiFetch(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };
  if (state.accessToken) {
    headers.Authorization = `Bearer ${state.accessToken}`;
  }
  const resp = await fetch(`${state.baseUrl}/api/v1${path}`, { ...options, headers });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(json.detail || `HTTP ${resp.status}`);
  }
  return json;
}

function showError(el, msg) {
  el.textContent = msg;
  el.classList.remove("hidden");
}

function clearErrors() {
  els.loginError.classList.add("hidden");
  els.mainError.classList.add("hidden");
}

async function loadResumes() {
  const data = await apiFetch("/resume/list");
  const completed = (data.items || []).filter((r) => r.status === "completed");
  els.resumeSelect.innerHTML = "";
  if (completed.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "Upload a resume on SmartHire first";
    els.resumeSelect.appendChild(opt);
    els.matchBtn.disabled = true;
    return;
  }
  completed.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = r.id;
    opt.textContent = r.filename;
    els.resumeSelect.appendChild(opt);
  });
  els.matchBtn.disabled = false;
}

async function init() {
  const stored = await chrome.storage.local.get(["baseUrl", "accessToken"]);
  if (stored.baseUrl) state.baseUrl = stored.baseUrl;
  if (stored.accessToken) state.accessToken = stored.accessToken;
  els.apiBaseInput.value = state.baseUrl;

  if (state.accessToken) {
    try {
      await loadResumes();
      els.loginView.classList.add("hidden");
      els.mainView.classList.remove("hidden");
      els.logoutBtn.classList.remove("hidden");
      return;
    } catch {
      state.accessToken = null;
      await chrome.storage.local.remove("accessToken");
    }
  }
}

els.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearErrors();
  els.loginBtn.disabled = true;
  state.baseUrl = (els.apiBaseInput.value || DEFAULT_BASE_URL).replace(/\/$/, "");
  try {
    const tokens = await apiFetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: els.emailInput.value.trim(),
        password: els.passwordInput.value,
      }),
    });
    state.accessToken = tokens.access_token;
    await chrome.storage.local.set({ baseUrl: state.baseUrl, accessToken: state.accessToken });
    await loadResumes();
    els.loginView.classList.add("hidden");
    els.mainView.classList.remove("hidden");
    els.logoutBtn.classList.remove("hidden");
  } catch (err) {
    showError(els.loginError, err.message || "Sign-in failed");
  } finally {
    els.loginBtn.disabled = false;
  }
});

els.logoutBtn.addEventListener("click", async () => {
  state.accessToken = null;
  await chrome.storage.local.remove("accessToken");
  els.mainView.classList.add("hidden");
  els.logoutBtn.classList.add("hidden");
  els.loginView.classList.remove("hidden");
});

function extractActiveTabJob() {
  const scripts = Array.from(document.querySelectorAll('script[type="application/ld+json"]'));
  for (const s of scripts) {
    try {
      const data = JSON.parse(s.textContent || "{}");
      const nodes = Array.isArray(data) ? data : data["@graph"] || [data];
      const jp = nodes.find((n) => n && n["@type"] === "JobPosting");
      if (jp && jp.title && jp.description) {
        const div = document.createElement("div");
        div.innerHTML = jp.description;
        return {
          title: String(jp.title).trim().slice(0, 255),
          company: jp.hiringOrganization?.name ? String(jp.hiringOrganization.name).trim() : "",
          description: (div.innerText || div.textContent || "").trim().slice(0, 20000),
          url: window.location.href,
        };
      }
    } catch {
      // ignore invalid ld+json
    }
  }
  const h1 = document.querySelector("h1")?.innerText?.trim();
  const root = document.querySelector("main, article, [role='main']") || document.body;
  return {
    title: (h1 || document.title || "Imported Role").slice(0, 255),
    company: "",
    description: (root?.innerText || "").replace(/\n{3,}/g, "\n\n").trim().slice(0, 20000),
    url: window.location.href,
  };
}

els.matchBtn.addEventListener("click", async () => {
  clearErrors();
  const resumeId = els.resumeSelect.value;
  if (!resumeId) return;

  els.matchBtn.disabled = true;
  els.resultCard.classList.add("hidden");
  els.statusMsg.textContent = "Reading job posting from current tab…";
  els.statusMsg.classList.remove("hidden");

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) throw new Error("No active browser tab found.");

    const [{ result: pageJob }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractActiveTabJob,
    });

    if (!pageJob?.description || pageJob.description.length < 50) {
      throw new Error("Could not find enough job text on this page. Open the full job description.");
    }

    state.lastTabUrl = pageJob.url || "";
    els.statusMsg.textContent = `Scoring against "${pageJob.title}"…`;

    const createdJob = await apiFetch("/job/create", {
      method: "POST",
      body: JSON.stringify({
        title: pageJob.title,
        company: pageJob.company || undefined,
        description: pageJob.description,
      }),
    });
    state.lastJob = createdJob;

    const trigger = await apiFetch("/ats/analyze", {
      method: "POST",
      body: JSON.stringify({ resume_id: resumeId, job_id: createdJob.id }),
    });

    for (let i = 0; i < 40; i++) {
      await new Promise((r) => setTimeout(r, i < 3 ? 800 : 1500));
      const status = await apiFetch(`/ats/status/${trigger.task_id}`);
      if (status.message) els.statusMsg.textContent = status.message;
      if (status.state === "SUCCESS") break;
      if (status.state === "FAILURE") throw new Error(status.message || "ATS analysis failed");
    }

    const ats = await apiFetch(`/ats/score/${resumeId}?job_id=${createdJob.id}`);
    state.lastScore = Math.round(ats.overall_score);

    els.jobTitleEl.textContent = createdJob.title;
    els.jobCompanyEl.textContent = createdJob.company || "Imported from active tab";
    els.scoreBadge.textContent = `${state.lastScore}%`;
    els.scoreBadge.className = `score-badge ${state.lastScore >= 75 ? "high" : state.lastScore < 50 ? "low" : ""}`;

    const missing = (ats.detailed_report?.missing_keywords || []).slice(0, 8);
    els.missingChips.innerHTML = "";
    if (missing.length === 0) {
      els.missingChips.innerHTML = '<span class="muted">Strong keyword coverage!</span>';
    } else {
      missing.forEach((kw) => {
        const span = document.createElement("span");
        span.className = "chip";
        span.textContent = kw;
        els.missingChips.appendChild(span);
      });
    }

    els.resultCard.classList.remove("hidden");
  } catch (err) {
    showError(els.mainError, err.message || "Could not match this page.");
  } finally {
    els.statusMsg.classList.add("hidden");
    els.matchBtn.disabled = false;
  }
});

els.trackBtn.addEventListener("click", async () => {
  if (!state.lastJob) return;
  els.trackBtn.disabled = true;
  try {
    await apiFetch("/tracker/create", {
      method: "POST",
      body: JSON.stringify({
        role_title: state.lastJob.title,
        company: state.lastJob.company || undefined,
        job_id: state.lastJob.id,
        resume_id: els.resumeSelect.value || undefined,
        ats_score: state.lastScore,
        job_url: state.lastTabUrl || undefined,
        stage: "saved",
      }),
    });
    els.trackBtn.textContent = "✓ Pinned";
  } catch (err) {
    showError(els.mainError, err.message || "Could not pin job");
    els.trackBtn.disabled = false;
  }
});

els.openAppBtn.addEventListener("click", () => {
  const resumeId = els.resumeSelect.value;
  chrome.tabs.create({ url: `${state.baseUrl}/jobs?resume=${encodeURIComponent(resumeId)}` });
});

init();
