/**
 * Scout - Frontend controller for the Scout discovery page.
 *
 * Talks to /api/scout/* endpoints. State is kept on the server (in-memory
 * within the Flask process), so reloading the page restores the last
 * result via GET /api/scout/results.
 *
 * The gen breakdown in the summary line is rendered dynamically from
 * `summary.shelly_gens` (an object keyed by generation number), so any
 * future generation reported by Shelly devices appears automatically.
 */

const Scout = {
    state: {
        devices: [],
        cidr: null,
        startedAt: null,
        completedAt: null,
        summary: null,
    },

    elements: {},

    async init() {
        // Wait for i18n to be ready, since labels rely on it.
        await i18n.init();

        this.cacheElements();
        this.bindEvents();

        // Restore last results (if any) so a page refresh doesn't lose them.
        await this.restoreResults();

        // Try to auto-detect a sensible default subnet (only if input empty).
        if (!this.elements.cidrInput.value) {
            await this.autoDetect(/*silent=*/ true);
        }
    },

    cacheElements() {
        this.elements = {
            cidrInput: document.getElementById('scout-cidr'),
            detectBtn: document.getElementById('scout-detect-btn'),
            scanBtn: document.getElementById('scout-scan-btn'),
            clearBtn: document.getElementById('scout-clear-btn'),
            spinner: document.getElementById('scout-spinner'),
            error: document.getElementById('scout-error'),
            errorMsg: document.getElementById('scout-error-msg'),
            results: document.getElementById('scout-results'),
            resultsBody: document.getElementById('scout-results-body'),
            summary: document.getElementById('scout-summary'),
            countAll: document.getElementById('scout-count-all'),
            countShelly: document.getElementById('scout-count-shelly'),
            pdfAllBtn: document.getElementById('scout-pdf-all-btn'),
            pdfShellyBtn: document.getElementById('scout-pdf-shelly-btn'),
            // Pool elements
            poolSection: document.getElementById('scout-pool'),
            poolDhcpStart: document.getElementById('scout-dhcp-start'),
            poolDhcpEnd: document.getElementById('scout-dhcp-end'),
            poolNoDhcp: document.getElementById('scout-no-dhcp'),
            poolReserve: document.getElementById('scout-reserve'),
            poolRequired: document.getElementById('scout-pool-required'),
            poolBtn: document.getElementById('scout-pool-btn'),
            poolValidationHint: document.getElementById(
                'scout-pool-validation-hint'),
            poolResult: document.getElementById('scout-pool-result'),
            poolBody: document.getElementById('scout-pool-body'),
        };
    },

    bindEvents() {
        this.elements.detectBtn.addEventListener(
            'click', () => this.autoDetect(false)
        );
        this.elements.scanBtn.addEventListener(
            'click', () => this.startScan()
        );
        this.elements.clearBtn.addEventListener(
            'click', () => this.clearResults()
        );

        // Filter radios: re-render the table on change.
        document.querySelectorAll('input[name="scout-filter"]').forEach(r => {
            r.addEventListener('change', () => this.renderTable());
        });

        this.elements.pdfAllBtn.addEventListener(
            'click', () => this.exportPdf(false)
        );
        this.elements.pdfShellyBtn.addEventListener(
            'click', () => this.exportPdf(true)
        );

        // Allow pressing Enter in the CIDR input to start the scan.
        this.elements.cidrInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !this.elements.scanBtn.disabled) {
                this.startScan();
            }
        });

        // Pool: live-update the "required" hint when reserve changes.
        this.elements.poolReserve.addEventListener('input', () =>
            this.updateRequiredHint()
        );
        this.elements.poolNoDhcp.addEventListener('change', () => {
            this.toggleDhcpInputs();
            this.validatePoolForm();
        });
        this.elements.poolDhcpStart.addEventListener('input', () =>
            this.validatePoolForm()
        );
        this.elements.poolDhcpEnd.addEventListener('input', () =>
            this.validatePoolForm()
        );
        this.elements.poolBtn.addEventListener('click', () =>
            this.computePool()
        );
    },

    /* --- Network calls --- */

    async autoDetect(silent) {
        try {
            const r = await fetch('/api/scout/detect-subnet');
            const data = await r.json();
            if (data.success && data.cidr) {
                this.elements.cidrInput.value = data.cidr;
                if (!silent) {
                    this.toast(
                        i18n.t('scout.toast_detected') ||
                            `Detected subnet: ${data.cidr}`,
                        'success'
                    );
                }
            } else if (!silent) {
                this.toast(
                    i18n.t('scout.toast_detect_failed') ||
                        'Could not auto-detect subnet',
                    'warning'
                );
            }
        } catch (err) {
            if (!silent) {
                this.toast(
                    i18n.t('scout.toast_detect_failed') ||
                        'Could not auto-detect subnet',
                    'error'
                );
            }
        }
    },

    async restoreResults() {
        try {
            const r = await fetch('/api/scout/results');
            const data = await r.json();
            if (!data.success || !data.state) return;

            const s = data.state;
            if (s.in_progress) {
                // A scan was triggered in another tab/session and is still
                // running. The UI cannot poll per design (synchronous API),
                // so just disable inputs and let the user wait it out.
                this.showSpinner();
                return;
            }
            if (s.devices && s.devices.length > 0) {
                this.applyResults({
                    cidr: s.cidr,
                    started_at: s.started_at,
                    completed_at: s.completed_at,
                    devices: s.devices,
                    summary: s.summary,
                });
                if (s.cidr) this.elements.cidrInput.value = s.cidr;

                // Restore pool calculation if present.
                if (s.pool && s.pool.computed_at) {
                    this.restorePoolUI(s.pool);
                }
            }
        } catch (err) {
            // Restoration is best-effort, never block on it.
            console.warn('Could not restore scout results:', err);
        }
    },

    async startScan() {
        const cidr = (this.elements.cidrInput.value || '').trim();
        if (!cidr) {
            this.toast(
                i18n.t('scout.toast_no_cidr') || 'Please enter a CIDR',
                'warning'
            );
            return;
        }

        this.hideError();
        this.hideResults();
        this.hidePool();
        this.showSpinner();
        this.setControlsBusy(true);

        try {
            const r = await fetch('/api/scout/scan', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ cidr }),
            });
            const data = await r.json();

            if (!data.success) {
                this.showError(data.error || 'Scan failed');
                return;
            }

            this.applyResults(data);
            this.toast(
                i18n.t('scout.toast_done') ||
                    `Scan complete: ${data.summary.total} devices, ` +
                    `${data.summary.shelly_total} Shellys`,
                'success'
            );
        } catch (err) {
            this.showError(String(err));
        } finally {
            this.hideSpinner();
            this.setControlsBusy(false);
        }
    },

    async clearResults() {
        try {
            await fetch('/api/scout/clear', { method: 'POST' });
        } catch (err) {
            console.warn('Server clear failed:', err);
        }
        this.state = {
            devices: [], cidr: null, startedAt: null,
            completedAt: null, summary: null,
        };
        this.hideResults();
        this.hidePool();
        this.elements.poolResult.style.display = 'none';
        this.elements.poolBody.innerHTML = '';
        this.elements.clearBtn.style.display = 'none';
    },

    exportPdf(onlyShelly) {
        const url = onlyShelly
            ? '/api/scout/report?only_shelly=1'
            : '/api/scout/report';
        const a = document.createElement('a');
        a.href = url;
        a.download = '';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
    },

    async computePool() {
        const noDhcp = this.elements.poolNoDhcp.checked;
        const dhcpStart = noDhcp
            ? '' : (this.elements.poolDhcpStart.value || '').trim();
        const dhcpEnd = noDhcp
            ? '' : (this.elements.poolDhcpEnd.value || '').trim();

        // Client-side guard. Mirror of the backend check; the button is
        // also disabled until validatePoolForm() flags the form as ready,
        // so this only triggers on programmatic calls or stale state.
        if (!noDhcp && (!dhcpStart || !dhcpEnd)) {
            this.toast(
                i18n.t('scout.pool_dhcp_required') ||
                    'Enter DHCP range or check "No DHCP / all static"',
                'warning'
            );
            return;
        }

        const reserve = Math.max(0, parseInt(
            this.elements.poolReserve.value, 10
        ) || 0);

        this.elements.poolBtn.disabled = true;
        try {
            const r = await fetch('/api/scout/pool-suggest', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    dhcp_start: dhcpStart,
                    dhcp_end: dhcpEnd,
                    no_dhcp: noDhcp,
                    reserve: reserve,
                }),
            });
            const data = await r.json();

            if (!data.success) {
                this.toast(data.error || 'Pool computation failed', 'error');
                return;
            }

            this.renderPoolResult(data);
        } catch (err) {
            this.toast(String(err), 'error');
        } finally {
            this.elements.poolBtn.disabled = false;
        }
    },

    /* --- Render --- */

    applyResults(data) {
        this.state.devices = data.devices || [];
        this.state.cidr = data.cidr;
        this.state.startedAt = data.started_at;
        this.state.completedAt = data.completed_at;
        this.state.summary = data.summary || this.summarize(this.state.devices);

        this.renderSummary();
        this.renderTable();
        this.showResults();
        this.showPool();
        this.updateRequiredHint();
        this.validatePoolForm();
        this.elements.clearBtn.style.display = '';
    },

    /**
     * Build the sorted "G1: 3, G2: 12, G4: 5" string from the summary.
     * Empty string when no Shellys were found.
     */
    formatGenBreakdown(shellyGens) {
        if (!shellyGens) return '';
        const entries = Object.keys(shellyGens)
            .map(k => [Number(k), shellyGens[k]])
            .filter(([g, _]) => Number.isFinite(g))
            .sort((a, b) => a[0] - b[0]);
        if (entries.length === 0) return '';
        return entries.map(([g, c]) => `G${g}: ${c}`).join(', ');
    },

    renderSummary() {
        const s = this.state.summary;
        if (!s) return;

        const cidrStr = this.state.cidr || '—';
        const completedShort = (this.state.completedAt || '')
            .replace('T', ' ').replace('Z', ' UTC');

        const tplDevices = i18n.t('scout.summary_devices') || 'devices';
        const tplShelly = i18n.t('scout.summary_shelly') || 'Shellys';
        const tplPrivacy = i18n.t('scout.summary_privacy') || 'privacy MACs';

        const genStr = this.formatGenBreakdown(s.shelly_gens);
        const genSuffix = genStr ? ` (${genStr})` : '';

        this.elements.summary.innerHTML = `
            <div class="scout-summary-line">
                <strong>${this.escape(cidrStr)}</strong> ·
                ${s.total} ${this.escape(tplDevices)} ·
                ${s.shelly_total} ${this.escape(tplShelly)}${genSuffix} ·
                ${s.privacy_mac} ${this.escape(tplPrivacy)}
            </div>
            <div class="scout-summary-line scout-summary-time">
                ${this.escape(completedShort)}
            </div>
        `;

        this.elements.countAll.textContent = s.total;
        this.elements.countShelly.textContent = s.shelly_total;
    },

    renderTable() {
        const filter = document.querySelector(
            'input[name="scout-filter"]:checked'
        ).value;

        const rows = this.state.devices
            .filter(d => filter === 'all' ? true : d.is_shelly)
            .map(d => this.renderRow(d))
            .join('');

        this.elements.resultsBody.innerHTML = rows ||
            `<tr><td colspan="7" class="scout-empty">
                ${i18n.t('scout.no_results') || 'No devices'}
             </td></tr>`;
    },

    renderRow(d) {
        const ping = d.responded_to_ping
            ? `<span class="ping-yes">yes</span>`
            : `<span class="ping-no">no</span>`;

        let vendor;
        if (d.vendor) {
            vendor = this.escape(d.vendor);
        } else if (d.is_privacy_mac) {
            vendor = `<span class="scout-muted">(Privacy MAC)</span>`;
        } else {
            vendor = `<span class="scout-muted">—</span>`;
        }

        let shellyCell;
        if (d.is_shelly) {
            const gen = d.shelly_gen
                ? `<span class="gen-badge">G${d.shelly_gen}</span> `
                : '';
            shellyCell = gen + this.escape(d.shelly_model || '?');
        } else {
            shellyCell = `<span class="scout-muted">—</span>`;
        }

        const cls = [];
        if (d.is_shelly) cls.push('is-shelly');
        if (d.is_privacy_mac) cls.push('is-privacy');

        return `
            <tr class="${cls.join(' ')}">
                <td class="ip-cell">${this.escape(d.ip)}</td>
                <td class="mac-cell">${this.escape(d.mac)}</td>
                <td>${ping}</td>
                <td>${vendor}</td>
                <td>${shellyCell}</td>
                <td class="fw-cell">${this.escape(d.shelly_fw || '')}</td>
                <td class="fw-cell">${this.escape(d.shelly_hostname || '')}</td>
            </tr>
        `;
    },

    renderPoolResult(data) {
        const ranges = data.ranges || [];
        const tplStatusFits = i18n.t('scout.pool_status_fits') || 'fits';
        const tplStatusTooSmall = i18n.t('scout.pool_status_too_small')
            || 'too small';
        const tplStatusRecommended = i18n.t('scout.pool_status_recommended')
            || 'recommended';

        const rows = ranges.map(r => {
            const cls = [];
            if (r.recommended) cls.push('is-recommended');
            else if (r.fits) cls.push('is-fits');
            else cls.push('is-toosmall');

            let statusHtml;
            if (r.recommended) {
                statusHtml =
                    `<span class="pool-status pool-status-rec">` +
                    `✓ ${this.escape(tplStatusRecommended)}</span>`;
            } else if (r.fits) {
                statusHtml =
                    `<span class="pool-status pool-status-fits">` +
                    `${this.escape(tplStatusFits)}</span>`;
            } else {
                statusHtml =
                    `<span class="pool-status pool-status-small">` +
                    `${this.escape(tplStatusTooSmall)}</span>`;
            }

            return `
                <tr class="${cls.join(' ')}">
                    <td class="ip-cell">${this.escape(r.start)}</td>
                    <td class="ip-cell">${this.escape(r.end)}</td>
                    <td>${r.size}</td>
                    <td>${statusHtml}</td>
                </tr>
            `;
        }).join('');

        this.elements.poolBody.innerHTML = rows ||
            `<tr><td colspan="4" class="scout-empty">
                ${i18n.t('scout.pool_no_ranges') || 'No free ranges found'}
             </td></tr>`;

        this.elements.poolResult.style.display = '';
    },

    /**
     * Restore the pool input fields and result table from a server-side
     * cached pool computation, so a page refresh keeps everything visible.
     */
    restorePoolUI(pool) {
        this.elements.poolDhcpStart.value = pool.dhcp_start || '';
        this.elements.poolDhcpEnd.value = pool.dhcp_end || '';
        this.elements.poolNoDhcp.checked = !!pool.no_dhcp;
        this.elements.poolReserve.value = pool.reserve != null
            ? pool.reserve : 10;
        this.toggleDhcpInputs();
        this.updateRequiredHint();
        this.validatePoolForm();
        this.renderPoolResult({
            ranges: pool.ranges || [],
        });
    },

    updateRequiredHint() {
        const shellyCount = (this.state.summary
            && this.state.summary.shelly_total) || 0;
        const reserve = Math.max(0, parseInt(
            this.elements.poolReserve.value, 10
        ) || 0);
        const required = shellyCount + reserve;
        const tpl = i18n.t('scout.pool_required_hint') ||
            'Need {required} contiguous IPs ({shellys} Shellys + {reserve} reserve)';
        this.elements.poolRequired.textContent = tpl
            .replace('{required}', required)
            .replace('{shellys}', shellyCount)
            .replace('{reserve}', reserve);
    },

    toggleDhcpInputs() {
        const disabled = this.elements.poolNoDhcp.checked;
        this.elements.poolDhcpStart.disabled = disabled;
        this.elements.poolDhcpEnd.disabled = disabled;
    },

    /**
     * Decide whether the pool form is ready to submit.
     *
     * Rule: either the DHCP range is fully provided (both start and end)
     * OR the "No DHCP / all static" checkbox is set. Anything else is
     * insufficient input - we don't want a silent fall-through to "no
     * DHCP filter" because that misled users in the past.
     *
     * Updates the button state and the inline hint visibility.
     */
    validatePoolForm() {
        const noDhcp = this.elements.poolNoDhcp.checked;
        const start = (this.elements.poolDhcpStart.value || '').trim();
        const end = (this.elements.poolDhcpEnd.value || '').trim();

        const ready = noDhcp || (start.length > 0 && end.length > 0);

        this.elements.poolBtn.disabled = !ready;
        if (this.elements.poolValidationHint) {
            this.elements.poolValidationHint.classList.toggle(
                'is-satisfied', ready
            );
        }
    },

    /**
     * Compute summary locally as a fallback when the server didn't
     * include one.
     */
    summarize(devices) {
        const s = {
            total: devices.length,
            shelly_total: 0,
            shelly_gens: {},
            privacy_mac: 0,
            unknown_vendor: 0,
        };
        for (const d of devices) {
            if (d.is_shelly) {
                s.shelly_total++;
                const g = d.shelly_gen;
                if (typeof g === 'number') {
                    s.shelly_gens[g] = (s.shelly_gens[g] || 0) + 1;
                }
            }
            if (d.is_privacy_mac) s.privacy_mac++;
            if (!d.vendor && !d.is_privacy_mac) s.unknown_vendor++;
        }
        return s;
    },

    /* --- UI helpers --- */

    showSpinner()  { this.elements.spinner.style.display = ''; },
    hideSpinner()  { this.elements.spinner.style.display = 'none'; },
    showResults()  { this.elements.results.style.display = ''; },
    hideResults()  { this.elements.results.style.display = 'none'; },
    showPool()     { this.elements.poolSection.style.display = ''; },
    hidePool()     { this.elements.poolSection.style.display = 'none'; },
    showError(msg) {
        this.elements.errorMsg.textContent = msg;
        this.elements.error.style.display = '';
    },
    hideError()    { this.elements.error.style.display = 'none'; },

    setControlsBusy(busy) {
        this.elements.scanBtn.disabled = busy;
        this.elements.detectBtn.disabled = busy;
        this.elements.cidrInput.disabled = busy;
    },

    escape(s) {
        return String(s ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    },

    toast(msg, type) {
        const t = document.createElement('div');
        t.className = 'scout-toast scout-toast-' + (type || 'info');
        t.textContent = msg;
        document.body.appendChild(t);
        requestAnimationFrame(() => t.classList.add('show'));
        setTimeout(() => {
            t.classList.remove('show');
            setTimeout(() => t.remove(), 250);
        }, 3000);
    },
};

document.addEventListener('DOMContentLoaded', () => Scout.init());
