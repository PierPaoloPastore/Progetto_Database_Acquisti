document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("import-form");
    const fileInput = document.getElementById("files");
    const submitBtn = document.getElementById("import-submit-btn");
    const serverForm = document.getElementById("server-import-form");
    const serverBtn = document.getElementById("server-import-btn");
    const serverFolderInput = document.getElementById("server_folder");
    const progressBox = document.getElementById("import-progress");
    const progressText = document.getElementById("import-progress-text");
    const progressCount = document.getElementById("import-progress-count");
    const progressBar = document.getElementById("import-progress-bar");
    const summaryCard = document.getElementById("import-summary-live");
    const summaryServer = document.getElementById("import-summary-server");
    const summaryTotal = document.getElementById("import-summary-total");
    const summaryImported = document.getElementById("import-summary-imported");
    const summarySkipped = document.getElementById("import-summary-skipped");
    const summaryWarnings = document.getElementById("import-summary-warnings");
    const summaryErrors = document.getElementById("import-summary-errors");
    const summaryNarrative = document.getElementById("import-summary-narrative");
    const summaryReport = document.getElementById("import-summary-report");
    const summaryReportPath = document.getElementById("import-summary-report-path");
    const summaryReportLink = document.getElementById("import-summary-report-link");
    const summaryErrorsList = document.getElementById("import-summary-errors-list");
    const summaryErrorsBody = document.getElementById("import-summary-errors-body");
    let importSubmitting = false;

    if (!form || !fileInput) {
        return;
    }

    const MAX_BATCH_BYTES = 8 * 1024 * 1024;
    const MAX_BATCH_FILES = 200;
    const SERVER_LIMIT_BYTES = 16 * 1024 * 1024;

    const buildBatches = (files) => {
        const batches = [];
        let current = [];
        let currentBytes = 0;

        files.forEach((file) => {
            const exceedsBatch =
                current.length > 0 &&
                (currentBytes + file.size > MAX_BATCH_BYTES || current.length >= MAX_BATCH_FILES);

            if (exceedsBatch) {
                batches.push(current);
                current = [];
                currentBytes = 0;
            }

            current.push(file);
            currentBytes += file.size;
        });

        if (current.length > 0) {
            batches.push(current);
        }

        return batches;
    };

    const toggleDisabled = (disabled) => {
        if (submitBtn) {
            submitBtn.disabled = disabled;
        }
        if (serverBtn) {
            serverBtn.disabled = disabled;
        }
        if (serverFolderInput) {
            serverFolderInput.disabled = disabled;
        }
        fileInput.disabled = disabled;
    };

    const lockSubmitButton = (button, message) => {
        if (button) {
            button.disabled = true;
            button.dataset.originalHtml = button.innerHTML;
            button.innerHTML = `<span class="spinner-border spinner-border-sm" aria-hidden="true"></span> ${message}`;
        }
    };

    const unlockSubmitButton = (button) => {
        if (!button) return;
        button.disabled = false;
        if (button.dataset.originalHtml) {
            button.innerHTML = button.dataset.originalHtml;
        }
    };

    const updateProgress = (index, total, count) => {
        if (!progressBox || !progressBar || !progressText) {
            return;
        }
        progressBox.classList.remove("d-none");
        const pct = total > 0 ? Math.round((index / total) * 100) : 0;
        progressBar.style.width = `${pct}%`;
        progressText.textContent = `Batch ${index} di ${total}`;
        if (progressCount) {
            progressCount.textContent = `${count} file`;
        }
    };

    const startBusyProgress = (message) => {
        if (!progressBox || !progressBar || !progressText) {
            return;
        }
        progressBox.classList.remove("d-none");
        progressText.textContent = message;
        progressBar.style.width = "100%";
        progressBar.classList.add("progress-bar-striped", "progress-bar-animated");
        if (progressCount) {
            progressCount.textContent = "In corso...";
        }
    };

    const stopBusyProgress = (message) => {
        if (!progressBox || !progressBar || !progressText) {
            return;
        }
        progressText.textContent = message;
        progressBar.classList.remove("progress-bar-striped", "progress-bar-animated");
        if (progressCount) {
            progressCount.textContent = "";
        }
    };

    const showError = (message) => {
        if (progressText) {
            progressText.textContent = message;
        }
        if (progressBar) {
            progressBar.classList.add("bg-danger");
        }
    };

    const resetSummary = () => {
        if (summaryCard) {
            summaryCard.classList.add("d-none");
        }
        if (summaryReport) {
            summaryReport.classList.add("d-none");
        }
        if (summaryReportPath) {
            summaryReportPath.textContent = "";
        }
        if (summaryReportLink) {
            summaryReportLink.classList.add("d-none");
            summaryReportLink.removeAttribute("href");
        }
        if (summaryErrorsList) {
            summaryErrorsList.classList.add("d-none");
        }
        if (summaryErrorsBody) {
            summaryErrorsBody.innerHTML = "";
        }
        if (summaryNarrative) {
            summaryNarrative.classList.add("d-none");
            summaryNarrative.textContent = "";
        }
    };

    const buildNarrative = (summary) => {
        if (summary.narrative) return summary.narrative;
        const total = Number(summary.total_files || 0);
        const imported = Number(summary.imported || 0);
        const skipped = Number(summary.skipped || 0);
        const warnings = Number(summary.warnings || 0);
        const errors = Number(summary.errors || 0);
        if (!total) return "Non ho trovato file XML o P7M da importare.";
        if (imported === 0 && skipped > 0 && errors === 0 && warnings === 0) {
            return `Ho letto ${total} file, ma non ho inserito nuovi documenti: risultano gia presenti o duplicati.`;
        }
        if (imported === 0 && errors > 0) {
            return `Ho letto ${total} file, ma non ho inserito nuovi documenti. Ci sono ${errors} errori da controllare.`;
        }
        return `Ho letto ${total} file: ${imported} inseriti, ${skipped} saltati, ${warnings} warning, ${errors} errori.`;
    };

    const renderSummary = (summary, details) => {
        if (!summaryCard) {
            return;
        }
        summaryCard.classList.remove("d-none");
        if (summaryTotal) summaryTotal.textContent = summary.total_files;
        if (summaryImported) summaryImported.textContent = summary.imported;
        if (summarySkipped) summarySkipped.textContent = summary.skipped;
        if (summaryWarnings) summaryWarnings.textContent = summary.warnings || 0;
        if (summaryErrors) summaryErrors.textContent = summary.errors;
        if (summaryNarrative) {
            summaryNarrative.textContent = summary.operator_message || buildNarrative(summary);
            const technical = document.getElementById("import-technical-details");
            if (technical) technical.open = !summary.operator_message;
            summaryNarrative.classList.remove("d-none");
            if (summary.retry_temporary_url) {
                const retry = document.createElement("form");
                retry.method = "post"; retry.action = summary.retry_temporary_url;
                const token = document.createElement("input");
                token.type = "hidden"; token.name = "csrf_token"; token.value = summary.csrf_token;
                const button = document.createElement("button");
                button.className = "btn btn-sm btn-outline-primary mt-2";
                button.textContent = "Riprova gli errori temporanei";
                retry.appendChild(token); retry.appendChild(button); summaryNarrative.appendChild(retry);
            }
        }
        if (summaryReport && summaryReportLink) {
            const baseUrl = summaryReportLink.getAttribute("data-report-url");
            const paths = summary.report_paths || (summary.report_path ? [summary.report_path] : []);
            summaryReport.querySelectorAll(".batch-report").forEach(link => link.remove());
            summaryReportLink.classList.add("d-none");
            if (summaryReportPath) summaryReportPath.textContent = "";
            paths.forEach((path, index) => {
                const link = document.createElement("a");
                const url = new URL(baseUrl, window.location.origin);
                url.searchParams.set("name", path.split(/[\\/]/).pop());
                link.href = url.toString();
                link.textContent = `Report CSV ${index + 1} `;
                link.className = "batch-report ms-2";
                summaryReport.appendChild(link);
            });
            summaryReport.classList.toggle("d-none", paths.length === 0);
        }

        if (summaryErrorsList && summaryErrorsBody) {
            if (details.length > 0) {
                summaryErrorsList.classList.remove("d-none");
                summaryErrorsBody.innerHTML = "";
                (summary.file_groups || []).forEach(group => {
                    const row = document.createElement("tr");
                    row.dataset.category = group.category;
                    const fileCell = document.createElement("td");
                    fileCell.className = "import-filename";
                    fileCell.textContent = group.file_name;
                    const statusCell = document.createElement("td");
                    const badge = document.createElement("span");
                    badge.className = `badge bg-${group.tone}${["warning", "info"].includes(group.tone) ? " text-dark" : ""}`;
                    badge.textContent = group.label;
                    statusCell.appendChild(badge);
                    const info = document.createElement("td");
                    const technical = document.createElement("details");
                    technical.className = "small text-muted";
                    const title = document.createElement("summary");
                    title.textContent = "Dettagli tecnici e confronto file";
                    technical.appendChild(title);
                    const more = document.createElement("details");
                    const moreTitle = document.createElement("summary");
                    moreTitle.textContent = `Altri esiti nello stesso file (${group.details.length - 1})`;
                    more.appendChild(moreTitle);
                    group.details.forEach((item, index) => {
                        const body = document.createElement("div");
                        body.className = "mb-2";
                        body.style.whiteSpace = "pre-line";
                        body.textContent = (item.document_number
                            ? `${item.document_number} · Emessa il ${item.document_date || "N/D"}\n${item.supplier_name || ""}\nIntestazione: ${item.legal_entity_name || "N/D"}\n` : "")
                            + (item.message || "")
                            + (item.consequence ? `\nConseguenza: ${item.consequence}` : "")
                            + (item.action ? `\nAzione consigliata: ${item.action}` : "")
                            + (item.created_at ? `\nTentativo: ${item.created_at}` : "")
                            + (item.status === "skipped" ? `\nNessuna nuova fattura creata. Importazione precedente: ${item.existing_imported_at || "Data importazione non disponibile"}` : "");
                        if (item.document_url) {
                            const link = document.createElement("a");
                            link.href = item.document_url;
                            link.textContent = ` Documento #${item.invoice_id}`;
                            body.appendChild(link);
                        }
                        (index === 0 ? info : more).appendChild(body);
                        const line = document.createElement("div");
                        line.textContent = `Esito: ${item.status_label} · Fase: ${item.stage || "N/D"}`
                            + (item.error_type ? ` · Codice: ${item.error_type}` : "")
                            + (item.existing_file_name ? ` · File già presente: ${item.existing_file_name}` : "")
                            + (item.attempt_id ? ` · Tentativo: ${item.attempt_id}` : "");
                        if (item.technical) line.textContent += ` · Diagnosi: ${JSON.stringify(item.technical)}`;
                        if (item.signature_status) line.textContent += ` · Firma: ${item.signature_status} · Certificato: ${item.certificate_status}`;
                        technical.appendChild(line);
                    });
                    if (group.details.length > 1) info.appendChild(more);
                    info.appendChild(technical);
                    const first = group.details[0] || {};
                    if (first.original_url) {
                        const original = document.createElement("a");
                        original.href = first.original_url;
                        original.textContent = "Scarica originale";
                        original.className = "btn btn-sm btn-outline-secondary mt-2";
                        info.appendChild(original);
                    }
                    if (first.retry_url) {
                        const retry = document.createElement("form");
                        retry.method = "post"; retry.action = first.retry_url;
                        const token = document.createElement("input");
                        token.type = "hidden"; token.name = "csrf_token"; token.value = first.csrf_token;
                        const button = document.createElement("button");
                        button.className = "btn btn-sm btn-outline-primary mt-2";
                        button.textContent = "Rielabora originale";
                        retry.appendChild(token); retry.appendChild(button); info.appendChild(retry);
                    }
                    row.appendChild(fileCell);
                    row.appendChild(statusCell);
                    row.appendChild(info);
                    summaryErrorsBody.appendChild(row);
                });
                summaryErrorsList.dispatchEvent(new Event("import-details-updated"));

            } else {
                summaryErrorsList.classList.add("d-none");
            }
        }
    };

    const recoveryLink = document.getElementById("import-last-batch");
    const rememberBatch = (batchId) => {
        const url = new URL(form.action || window.location.href, window.location.href);
        url.searchParams.set("batch_id", batchId);
        if (recoveryLink) {
            recoveryLink.href = url.toString();
            recoveryLink.classList.remove("d-none");
        }
        try { sessionStorage.setItem("last-import-batch", batchId); } catch (_) { /* Link resta disponibile. */ }
    };
    try {
        const lastBatch = sessionStorage.getItem("last-import-batch");
        if (lastBatch) rememberBatch(lastBatch);
    } catch (_) { /* Storage browser facoltativo. */ }
    const startBatch = () => {
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 15) | 64;
        bytes[8] = (bytes[8] & 63) | 128;
        const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
        const id = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
        rememberBatch(id);
        return id;
    };

    const startLiveProgress = (batchId, totalFiles) => {
        const status = document.createElement("div");
        status.className = "small mt-2";
        progressBox.appendChild(status);
        const url = new URL(`status/${batchId}`, form.action || window.location.href);
        const started = Date.now();
        let changed = started;
        let signature = "";
        let stopped = false;
        let timer;
        let controller;
        status.textContent = "In attesa del primo aggiornamento dal server...";
        const poll = async () => {
            controller = new AbortController();
            const timeout = setTimeout(() => controller.abort(), 10000);
            try {
                const response = await fetch(url, {
                    credentials: "same-origin", cache: "no-store", signal: controller.signal,
                    headers: { Accept: "application/json" },
                });
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const data = await response.json();
                if (stopped) return;
                const completed = data.completed_files ?? Math.max(0, data.total_files - (data.reconcile || 0));
                const total = totalFiles || data.total_files;
                const active = (data.details || []).find(item => ["started", "reconcile"].includes(item.status));
                const next = JSON.stringify([completed, active?.file_name, active?.stage]);
                if (next !== signature) { changed = Date.now(); signature = next; }
                const seconds = Math.floor((Date.now() - started) / 1000);
                const idle = Math.floor((Date.now() - changed) / 1000);
                status.textContent = `${completed}${total ? ` di ${total}` : ""} file con esito disponibile · ${seconds}s trascorsi.`
                    + (active ? ` In corso o da verificare: ${active.file_name}.` : "")
                    + (idle >= 60 ? ` Nessun nuovo avanzamento da ${idle}s; il server risponde. Attendi o consulta il riepilogo, senza rilanciare l'importazione.` : "");
                if (total) {
                    const percent = Math.min(100, Math.round(completed / total * 100));
                    progressBar.style.width = `${percent}%`;
                    progressBar.setAttribute("aria-valuenow", percent);
                }
            } catch (_) {
                if (!stopped) status.textContent = "Aggiornamento non disponibile: l'importazione potrebbe continuare. Nuovo controllo tra 5 secondi; non rilanciarla.";
            } finally {
                clearTimeout(timeout);
                if (!stopped) timer = setTimeout(poll, 5000);
            }
        };
        timer = setTimeout(poll, 1000);
        return () => {
            stopped = true;
            clearTimeout(timer);
            controller?.abort();
            status.remove();
        };
    };

    const uploadBatch = async (batch, batchId) => {
        const formData = new FormData();
        formData.append("batch_id", batchId);
        batch.forEach((file) => {
            const name = file.webkitRelativePath || file.name;
            formData.append("files", file, name);
        });

        const response = await fetch(form.action, {
            method: "POST",
            body: formData,
            headers: {
                "X-Requested-With": "XMLHttpRequest",
                Accept: "application/json",
            },
            credentials: "same-origin",
        });

        if (!response.ok) {
            throw new Error(`Errore HTTP ${response.status}`);
        }

        return response.json();
    };

    form.addEventListener("submit", async (event) => {
        if (importSubmitting) {
            event.preventDefault();
            return;
        }
        event.preventDefault();
        importSubmitting = true;
        lockSubmitButton(submitBtn, "Importazione...");

        const files = Array.from(fileInput.files || []);
        if (files.length === 0) {
            importSubmitting = false;
            unlockSubmitButton(submitBtn);
            return;
        }

        const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
        const tooLarge = files.filter((file) => file.size > SERVER_LIMIT_BYTES);
        if (tooLarge.length > 0) {
            alert(`Alcuni file superano il limite di ${Math.round(SERVER_LIMIT_BYTES / (1024 * 1024))}MB.`);
            importSubmitting = false;
            unlockSubmitButton(submitBtn);
            return;
        }

        const batches = buildBatches(files);

        event.preventDefault();
        toggleDisabled(true);
        resetSummary();
        if (summaryServer) {
            summaryServer.classList.add("d-none");
        }
        if (progressBox) {
            progressBox.classList.remove("d-none");
        }
        if (progressBar) {
            progressBar.classList.remove("bg-danger");
        }

        const batchId = startBatch();
        const stopLiveProgress = startLiveProgress(batchId, files.length);
        const aggregate = {
            total_files: 0,
            imported: 0,
            skipped: 0,
            warnings: 0,
            errors: 0,
            details: [],
            file_groups: [],
            report_paths: [],
        };

        try {
            for (let index = 0; index < batches.length; index += 1) {
                const batch = batches[index];
                updateProgress(index, batches.length, aggregate.total_files);
                progressText.textContent = `Elaborazione gruppo ${index + 1} di ${batches.length}...`;
                const data = await uploadBatch(batch, batchId);

                aggregate.total_files += data.total_files || batch.length;
                aggregate.file_groups.push(...(data.file_groups || []));
                const priority = { problems: 0, not_processed: 1, warning: 2, success: 3, duplicate: 4, metadata: 5 };
                aggregate.file_groups.sort((a, b) => priority[a.category] - priority[b.category]);
                aggregate.imported += data.imported || 0;
                aggregate.skipped += data.skipped || 0;
                aggregate.warnings += data.warnings || 0;
                aggregate.errors += data.errors || 0;
                for (const key of ["processed", "completed_files", "metadata_files", "review_files", "failed_files", "temporary_files", "unprocessed_files", "recognized_invoice_files"]) {
                    aggregate[key] = (aggregate[key] || 0) + (data[key] || 0);
                }
                if (data.report_path) aggregate.report_paths.push(data.report_path);
                if (Array.isArray(data.details)) {
                    aggregate.details = aggregate.details.concat(data.details);
                }
            }

            const finalUrl = new URL(`status/${batchId}`, form.action || window.location.href);
            const finalResponse = await fetch(finalUrl, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
            if (!finalResponse.ok) throw new Error("Riepilogo finale non disponibile");
            const finalSummary = await finalResponse.json();
            Object.assign(aggregate, finalSummary);
            updateProgress(batches.length, batches.length, aggregate.total_files);
            renderSummary(aggregate, aggregate.details || []);
        } catch (error) {
            try {
                const statusUrl = new URL(`status/${batchId}`, form.action || window.location.href);
                const response = await fetch(statusUrl, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } });
                if (response.ok) Object.assign(aggregate, await response.json());
            } catch (_) { /* Il collegamento persistente consente un nuovo controllo. */ }
            renderSummary(aggregate, aggregate.details || []);
            showError(`Risposta interrotta: il batch ${batchId} potrebbe essere già registrato. ${files.length} file selezionati; ${aggregate.total_files} risultano nel riepilogo disponibile. Controlla il batch prima di riprovare.`);
        } finally {
            stopLiveProgress();
            importSubmitting = false;
            toggleDisabled(false);
            unlockSubmitButton(submitBtn);
        }
    });

    if (serverForm) {
        serverForm.addEventListener("submit", async (event) => {
            if (importSubmitting) {
                event.preventDefault();
                return;
            }
            if (serverFolderInput && !serverFolderInput.value.trim()) {
                event.preventDefault();
                alert("Inserisci un percorso server valido.");
                return;
            }
            event.preventDefault();
            importSubmitting = true;
            const serverData = new FormData(serverForm);
            toggleDisabled(true);
            lockSubmitButton(serverBtn, "Importazione...");
            const batchId = startBatch();
            serverData.append("batch_id", batchId);
            resetSummary();
            if (summaryServer) {
                summaryServer.classList.add("d-none");
            }
            if (progressBar) {
                progressBar.classList.remove("bg-danger");
            }
            startBusyProgress("Import cartella server in corso...");
            const stopLiveProgress = startLiveProgress(batchId);

            try {
                const targetUrl = serverForm.getAttribute("action") || window.location.href;
                const response = await fetch(targetUrl, {
                    method: "POST",
                    body: serverData,
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        Accept: "application/json",
                    },
                    credentials: "same-origin",
                });
                if (!response.ok) {
                    throw new Error(`Errore HTTP ${response.status}`);
                }
                const data = await response.json();
                stopBusyProgress("Import cartella server completato.");
                if (progressCount) progressCount.textContent = `${data.total_files} file`;
                if (progressBar) progressBar.style.width = "100%";
                renderSummary(data, data.details || []);
            } catch (error) {
                showError("Risposta interrotta: alcuni documenti potrebbero essere registrati. Ricarica il riepilogo prima di riprovare.");
            } finally {
                stopLiveProgress();
                progressBar?.classList.remove("progress-bar-striped", "progress-bar-animated");
                importSubmitting = false;
                toggleDisabled(false);
                unlockSubmitButton(serverBtn);
            }
        });
    }
});
