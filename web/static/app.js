(() => {
  const TOTAL_REQUIRED = 20;

  const state = {
    exam: null,
    answers: {},
    isGenerating: false,
    isSubmitting: false,
    result: null,
    startedAtMs: null,
    timerHandle: null,
  };

  const els = {
    launchPanel: document.getElementById("launch-panel"),
    topicInput: document.getElementById("topic-focus-input"),
    generateBtn: document.getElementById("generate-exam-btn"),
    newExamBtn: document.getElementById("new-exam-btn"),
    loadingBanner: document.getElementById("loading-banner"),
    loadingTitle: document.getElementById("loading-title"),
    errorBanner: document.getElementById("error-banner"),
    examWorkspace: document.getElementById("exam-workspace"),
    progressText: document.getElementById("progress-text"),
    progressFill: document.getElementById("progress-fill"),
    timerText: document.getElementById("timer-text"),
    questionNav: document.getElementById("question-nav"),
    questionsContainer: document.getElementById("questions-container"),
    examForm: document.getElementById("exam-form"),
    submitBar: document.getElementById("submit-bar"),
    submitHint: document.getElementById("submit-hint"),
    submitBtn: document.getElementById("submit-exam-btn"),
    resultsPanel: document.getElementById("results-panel"),
    resultsBadge: document.getElementById("results-badge"),
    resultsHeadline: document.getElementById("results-headline"),
    resultsSubtext: document.getElementById("results-subtext"),
    scoreBig: document.getElementById("score-big"),
    scorePct: document.getElementById("score-pct"),
    domainScoresList: document.getElementById("domain-scores-list"),
    traceFooter: document.getElementById("trace-footer"),
    traceIdDisplay: document.getElementById("trace-id-display"),
  };

  function randomHex(byteCount) {
    const bytes = new Uint8Array(byteCount);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function createW3cTraceparent() {
    const traceId = randomHex(16);
    const spanId = randomHex(8);
    return { traceId, header: `00-${traceId}-${spanId}-01` };
  }

  function showTraceId(traceId) {
    if (!traceId) return;
    els.traceIdDisplay.textContent = traceId;
    els.traceFooter.hidden = false;
  }

  function showError(message) {
    els.errorBanner.textContent = message;
    els.errorBanner.hidden = false;
  }

  function clearError() {
    els.errorBanner.textContent = "";
    els.errorBanner.hidden = true;
  }

  function startTimer() {
    stopTimer();
    state.startedAtMs = Date.now();
    els.timerText.textContent = "00:00";
    state.timerHandle = window.setInterval(() => {
      if (!state.startedAtMs) return;
      const elapsedSec = Math.floor((Date.now() - state.startedAtMs) / 1000);
      const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
      const ss = String(elapsedSec % 60).padStart(2, "0");
      els.timerText.textContent = `${mm}:${ss}`;
    }, 1000);
  }

  function stopTimer() {
    if (state.timerHandle) {
      window.clearInterval(state.timerHandle);
      state.timerHandle = null;
    }
  }

  function updateProgressAndSubmitGate() {
    const total = state.exam ? state.exam.questions.length : TOTAL_REQUIRED;
    const answeredCount = Object.keys(state.answers).length;
    const remaining = Math.max(0, total - answeredCount);
    const allAnswered = Boolean(state.exam) && answeredCount === total && total === TOTAL_REQUIRED;
    const canSubmit = allAnswered && !state.isSubmitting && !state.result;

    els.progressText.textContent = `${answeredCount} / ${total} answered`;
    els.progressFill.style.width = `${Math.round((answeredCount / total) * 100)}%`;

    els.submitBtn.disabled = !canSubmit;
    els.submitBtn.setAttribute("aria-disabled", String(!canSubmit));

    if (state.isSubmitting) {
      els.submitBtn.textContent = "Grading Exam...";
      els.submitHint.textContent = "Submitting your 20 answers for server-side grading...";
      els.submitHint.classList.remove("ready");
    } else if (state.result) {
      els.submitBar.hidden = true;
    } else if (allAnswered) {
      els.submitBar.hidden = false;
      els.submitBtn.textContent = "Submit Exam";
      els.submitHint.textContent = "All 20 questions answered. Ready to submit!";
      els.submitHint.classList.add("ready");
    } else {
      els.submitBar.hidden = false;
      els.submitBtn.textContent = `Submit Exam (${answeredCount} / ${total})`;
      els.submitHint.textContent = `Answer all 20 questions before submitting (${remaining} remaining).`;
      els.submitHint.classList.remove("ready");
    }

    // Update navigator pills
    if (state.exam && !state.result) {
      state.exam.questions.forEach((q) => {
        const pill = document.getElementById(`nav-pill-${q.question_id}`);
        if (pill) {
          pill.classList.toggle("answered", Boolean(state.answers[q.question_id]));
        }
      });
    }
  }

  function renderExam(exam) {
    state.exam = exam;
    state.answers = {};
    state.result = null;

    els.resultsPanel.hidden = true;
    els.submitBar.hidden = false;
    els.questionNav.innerHTML = "";
    els.questionsContainer.innerHTML = "";

    exam.questions.forEach((q) => {
      // Navigator pill
      const navBtn = document.createElement("button");
      navBtn.type = "button";
      navBtn.id = `nav-pill-${q.question_id}`;
      navBtn.className = "nav-pill";
      navBtn.textContent = String(q.number);
      navBtn.title = `Jump to Question ${q.number}`;
      navBtn.addEventListener("click", () => {
        const card = document.getElementById(`card-${q.question_id}`);
        if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      els.questionNav.appendChild(navBtn);

      // Question card
      const card = document.createElement("article");
      card.className = "card question-card";
      card.id = `card-${q.question_id}`;

      const meta = document.createElement("div");
      meta.className = "question-meta";

      const qNum = document.createElement("span");
      qNum.className = "question-number";
      qNum.textContent = `Question ${q.number} of ${exam.total_questions}`;

      const domainPill = document.createElement("span");
      domainPill.className = "pill";
      domainPill.textContent = q.domain_title;

      meta.appendChild(qNum);
      meta.appendChild(domainPill);

      const stem = document.createElement("p");
      stem.className = "question-stem";
      stem.textContent = q.scenario_stem;

      const fieldset = document.createElement("fieldset");
      fieldset.className = "choices-fieldset";

      const legend = document.createElement("legend");
      legend.className = "sr-only";
      legend.textContent = `Choices for Question ${q.number}`;
      fieldset.appendChild(legend);

      q.choices.forEach((choice) => {
        const label = document.createElement("label");
        label.className = "choice-option";
        label.id = `opt-${q.question_id}-${choice.label}`;

        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = q.question_id;
        radio.value = choice.label;
        radio.required = true;

        radio.addEventListener("change", () => {
          if (state.result) return;
          state.answers[q.question_id] = choice.label;
          q.choices.forEach((c) => {
            const optEl = document.getElementById(`opt-${q.question_id}-${c.label}`);
            if (optEl) optEl.classList.toggle("selected", c.label === choice.label);
          });
          updateProgressAndSubmitGate();
        });

        const keySpan = document.createElement("span");
        keySpan.className = "choice-label-key";
        keySpan.textContent = `${choice.label}.`;

        const textSpan = document.createElement("span");
        textSpan.textContent = choice.text;

        label.appendChild(radio);
        label.appendChild(keySpan);
        label.appendChild(textSpan);
        fieldset.appendChild(label);
      });

      const explanationSlot = document.createElement("div");
      explanationSlot.id = `explanation-${q.question_id}`;
      explanationSlot.hidden = true;

      card.appendChild(meta);
      card.appendChild(stem);
      card.appendChild(fieldset);
      card.appendChild(explanationSlot);
      els.questionsContainer.appendChild(card);
    });

    els.launchPanel.hidden = true;
    els.examWorkspace.hidden = false;
    updateProgressAndSubmitGate();
    startTimer();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function renderResults(result) {
    state.result = result;
    stopTimer();

    els.resultsBadge.textContent = result.passed_benchmark
      ? "Benchmark Met (70%+)"
      : "Keep Practicing";
    els.resultsBadge.className = `badge ${result.passed_benchmark ? "pass" : "review"}`;

    els.resultsHeadline.textContent = `You answered ${result.correct_count} out of ${result.total_questions} questions correctly.`;
    els.resultsSubtext.textContent = `Score: ${result.score_percent}% • Review explanations below to strengthen any missed domains.`;
    els.scoreBig.textContent = `${result.correct_count}/${result.total_questions}`;
    els.scorePct.textContent = `${result.score_percent}%`;

    // Domain breakdown
    els.domainScoresList.innerHTML = "";
    result.domain_scores.forEach((ds) => {
      const row = document.createElement("div");
      row.className = "domain-row";

      const title = document.createElement("span");
      title.textContent = ds.domain_title;

      const count = document.createElement("strong");
      count.textContent = `${ds.correct} / ${ds.total} (${ds.percent}%)`;

      const track = document.createElement("div");
      track.className = "domain-bar-track";
      const fill = document.createElement("div");
      fill.className = "domain-bar-fill";
      fill.style.width = `${ds.percent}%`;
      track.appendChild(fill);

      row.appendChild(title);
      row.appendChild(count);
      row.appendChild(track);
      els.domainScoresList.appendChild(row);
    });

    // Lock inputs & decorate each question card with correct/wrong highlight + explanation
    result.reviews.forEach((rev) => {
      const pill = document.getElementById(`nav-pill-${rev.question_id}`);
      if (pill) {
        pill.classList.remove("answered");
        pill.classList.add(rev.is_correct ? "correct" : "incorrect");
      }

      const radios = els.examForm.querySelectorAll(`input[name="${rev.question_id}"]`);
      radios.forEach((r) => {
        r.disabled = true;
      });

      const correctOpt = document.getElementById(`opt-${rev.question_id}-${rev.correct_choice}`);
      if (correctOpt) correctOpt.classList.add("is-correct");

      if (!rev.is_correct) {
        const selectedOpt = document.getElementById(`opt-${rev.question_id}-${rev.selected_choice}`);
        if (selectedOpt) selectedOpt.classList.add("is-wrong");
      }

      const exp = document.getElementById(`explanation-${rev.question_id}`);
      if (exp) {
        exp.className = `explanation-box ${rev.is_correct ? "correct" : "incorrect"}`;
        exp.innerHTML = "";
        const heading = document.createElement("strong");
        heading.textContent = rev.is_correct
          ? `Correct (${rev.correct_choice}) — `
          : `Incorrect (You selected ${rev.selected_choice}; Correct answer is ${rev.correct_choice}) — `;
        const body = document.createElement("span");
        body.textContent = rev.explanation;
        exp.appendChild(heading);
        exp.appendChild(body);
        exp.hidden = false;
      }
    });

    els.resultsPanel.hidden = false;
    updateProgressAndSubmitGate();
    els.resultsPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function safeParseJson(response) {
    const contentType = response.headers.get("content-type") || "";
    const text = await response.text();
    if (!contentType.includes("application/json")) {
      throw new Error(`Unexpected non-JSON response (HTTP ${response.status}).`);
    }
    return JSON.parse(text);
  }

  async function handleGenerateExam() {
    if (state.isGenerating) return;
    clearError();
    state.isGenerating = true;
    els.generateBtn.disabled = true;
    els.loadingBanner.hidden = false;
    if (els.loadingTitle) {
      els.loadingTitle.textContent = "Generating your 20-question exam... (0s elapsed)";
    }

    const { traceId, header } = createW3cTraceparent();
    try {
      const startResp = await fetch("/api/exams/jobs", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          traceparent: header,
        },
        body: JSON.stringify({
          topic_focus: (els.topicInput.value || "").trim(),
        }),
      });

      const job = await safeParseJson(startResp);
      if (!startResp.ok) {
        const msg = job?.detail?.message || job?.detail || "Failed to start exam generation.";
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }

      showTraceId(job.trace_id || traceId);

      // Poll every 2 seconds so reverse proxies never hit single-request idle timeouts
      let pollData = job;
      while (pollData.status === "running") {
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
        const pollResp = await fetch(`/api/exams/jobs/${encodeURIComponent(job.job_id)}`, {
          headers: { traceparent: header },
        });
        pollData = await safeParseJson(pollResp);
        if (!pollResp.ok) {
          throw new Error(pollData?.detail?.error || `Polling failed (HTTP ${pollResp.status})`);
        }
        if (els.loadingTitle) {
          els.loadingTitle.textContent = `Generating your 20-question exam... (${Math.round(
            pollData.elapsed_seconds || 0
          )}s elapsed)`;
        }
      }

      if (pollData.status === "failed" || !pollData.exam) {
        throw new Error(pollData.error || "Exam generation failed.");
      }

      showTraceId(pollData.trace_id || traceId);
      renderExam(pollData.exam);
    } catch (err) {
      showError(`Exam generation failed: ${err.message}`);
    } finally {
      state.isGenerating = false;
      els.generateBtn.disabled = false;
      els.loadingBanner.hidden = true;
    }
  }

  async function handleSubmitExam(event) {
    event.preventDefault();
    if (!state.exam || state.isSubmitting || state.result) return;
    if (Object.keys(state.answers).length !== TOTAL_REQUIRED) {
      updateProgressAndSubmitGate();
      return;
    }

    clearError();
    state.isSubmitting = true;
    updateProgressAndSubmitGate();

    const durationSeconds = state.startedAtMs
      ? Math.max(0, Math.round((Date.now() - state.startedAtMs) / 1000))
      : null;

    const { traceId, header } = createW3cTraceparent();
    try {
      const response = await fetch(`/api/exams/${encodeURIComponent(state.exam.exam_id)}/submit`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          traceparent: header,
        },
        body: JSON.stringify({
          answers: state.answers,
          duration_seconds: durationSeconds,
        }),
      });

      const data = await response.json();
      if (!response.ok) {
        const msg = data?.detail?.message || data?.detail || "Exam submission failed.";
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }

      showTraceId(data.trace_id || traceId);
      renderResults(data.result);
    } catch (err) {
      els.launchPanel.hidden = false;
      showError(`Submission failed: ${err.message}`);
    } finally {
      state.isSubmitting = false;
      updateProgressAndSubmitGate();
    }
  }

  els.generateBtn.addEventListener("click", handleGenerateExam);
  els.newExamBtn.addEventListener("click", () => {
    stopTimer();
    els.examWorkspace.hidden = true;
    els.launchPanel.hidden = false;
    clearError();
  });
  els.examForm.addEventListener("submit", handleSubmitExam);
})();
