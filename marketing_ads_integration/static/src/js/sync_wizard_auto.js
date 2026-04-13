/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { onMounted, onWillUnmount } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

patch(FormController.prototype, {
    setup() {
        super.setup();
        this.orm = useService("orm");
        this.notification = useService("notification");

        this.MAX_WORKERS = 10;
        this.isParallelProcessing = false;
        this.workerStates = {};
        this.globalStartTime = null;

        onMounted(() => {
            this._injectCustomCSS();
            this._renderWorkerSlots();
            this._customizeOdooModalHeader();

            this._startParallelSync();
            this.timerInterval = setInterval(() => this._updateWorkerTimers(), 1000);
        });

        onWillUnmount(() => {
            clearInterval(this.timerInterval);
        });
    },

    _injectCustomCSS() {
        if (document.getElementById('sync_custom_styles')) return;
        const style = document.createElement('style');
        style.id = 'sync_custom_styles';
        style.innerHTML = `
            .modal-dialog.sync-maximized {
                max-width: 98% !important;
                width: 98% !important;
                height: 95vh !important;
                margin: 2.5vh auto !important;
                transition: all 0.3s ease;
            }
            .modal-dialog.sync-maximized .modal-content {
                height: 100% !important;
            }
            .modal-dialog.sync-maximized .modal-body {
                overflow-y: auto !important;
            }
            
            .modal-header { position: relative; }
            #header_sync_timer {
                position: absolute;
                left: 50%;
                transform: translateX(-50%);
                font-family: monospace;
                font-size: 1.1rem;
                letter-spacing: 1px;
            }
        `;
        document.head.appendChild(style);
    },

    _customizeOdooModalHeader() {
        setTimeout(() => {
            const wrapper = document.getElementById('sync_wizard_wrapper');
            if (!wrapper) return;

            const modal = wrapper.closest('.modal-dialog');
            if (!modal) return;

            const header = modal.querySelector('.modal-header');
            if (!header) return;

            const title = header.querySelector('.modal-title');
            const closeBtn = header.querySelector('.btn-close');

            if (title) title.innerText = 'Sync Progress';

            if (!document.getElementById('header_sync_timer')) {
                const timerDiv = document.createElement('div');
                timerDiv.id = 'header_sync_timer';
                timerDiv.className = 'badge text-dark px-3 py-2';
                timerDiv.innerHTML = '⏱ 00:00';
                header.appendChild(timerDiv);
            }

            if (!document.getElementById('btn_maximize_modal')) {
                const maxBtn = document.createElement('button');
                maxBtn.id = 'btn_maximize_modal';
                maxBtn.type = 'button';
                maxBtn.className = 'btn btn-sm btn-outline-secondary me-3';
                maxBtn.title = 'Phóng to/Thu nhỏ';
                maxBtn.innerHTML = '<i class="fa fa-expand"></i>';

                maxBtn.onclick = (ev) => {
                    ev.preventDefault();
                    modal.classList.toggle('sync-maximized');
                    const isMaximized = modal.classList.contains('sync-maximized');

                    maxBtn.innerHTML = isMaximized ? '<i class="fa fa-compress"></i>' : '<i class="fa fa-expand"></i>';

                    document.querySelectorAll('.worker-col').forEach(col => {
                        col.classList.toggle('col-6', isMaximized);
                        col.classList.toggle('col-12', !isMaximized);
                    });

                    const logPanel = document.getElementById('sync_log_panel');
                    if (logPanel) {
                        logPanel.style.height = isMaximized ? 'calc(100vh - 380px)' : '350px';
                        logPanel.style.maxHeight = isMaximized ? 'none' : '350px';
                    }
                };

                header.insertBefore(maxBtn, closeBtn);
            }
        }, 50);
    },

    // KỸ THUẬT MỚI: Khóa cứng DOM Header chống Odoo re-render
    _lockHeaderUI(finalTimeText) {
        let attempts = 0;
        // Quét liên tục mỗi 100ms trong vòng 2.5 giây
        const lockInterval = setInterval(() => {
            attempts++;
            if (attempts > 25) {
                clearInterval(lockInterval);
                return;
            }

            const modal = document.querySelector('.modal-dialog');
            const header = modal ? modal.querySelector('.modal-header') : null;
            if (!header) return;

            // 1. Khóa cứng Đồng hồ Tổng
            let timeMsg = document.getElementById('header_sync_timer');
            if (!timeMsg) {
                timeMsg = document.createElement('div');
                timeMsg.id = 'header_sync_timer';
                timeMsg.style = 'position: absolute; left: 50%; transform: translateX(-50%); font-family: monospace; font-size: 1.1rem; letter-spacing: 1px;';
                header.appendChild(timeMsg);
            }
            timeMsg.innerText = finalTimeText;
            timeMsg.className = 'badge text-bg-success border shadow-sm text-white px-3 py-2';

            // 2. Bảo vệ luôn nút Phóng to (trường hợp Odoo quét mất)
            let maxBtn = document.getElementById('btn_maximize_modal');
            const closeBtn = header.querySelector('.btn-close');
            if (!maxBtn && closeBtn) {
                maxBtn = document.createElement('button');
                maxBtn.id = 'btn_maximize_modal';
                maxBtn.type = 'button';
                maxBtn.className = 'btn btn-sm btn-outline-secondary me-3';
                const isMaximized = modal.classList.contains('sync-maximized');
                maxBtn.innerHTML = isMaximized ? '<i class="fa fa-compress"></i>' : '<i class="fa fa-expand"></i>';
                maxBtn.onclick = (ev) => {
                    ev.preventDefault();
                    modal.classList.toggle('sync-maximized');
                    const currentlyMaximized = modal.classList.contains('sync-maximized');
                    maxBtn.innerHTML = currentlyMaximized ? '<i class="fa fa-compress"></i>' : '<i class="fa fa-expand"></i>';
                    document.querySelectorAll('.worker-col').forEach(col => {
                        col.classList.toggle('col-6', currentlyMaximized);
                        col.classList.toggle('col-12', !currentlyMaximized);
                    });
                    const logPanel = document.getElementById('sync_log_panel');
                    if (logPanel) {
                        logPanel.style.height = currentlyMaximized ? 'calc(100vh - 380px)' : '350px';
                        logPanel.style.maxHeight = currentlyMaximized ? 'none' : '350px';
                    }
                };
                header.insertBefore(maxBtn, closeBtn);
            }
        }, 100);
    },

    _renderWorkerSlots() {
        const container = document.getElementById('worker_slots_container');
        if (!container) return;

        let html = '';
        for (let i = 1; i <= this.MAX_WORKERS; i++) {
            html += `
                <div class="worker-col col-12 px-1 mb-2">
                    <div id="worker_card_${i}" class="card bg-light border-secondary shadow-sm h-100">
                        <div class="card-body p-2 d-flex align-items-center justify-content-between">
                            <div class="d-flex flex-column align-items-center me-3" style="min-width: 70px;">
                                <span class="badge text-bg-secondary mb-1" id="worker_${i}_badge">Luồng ${i}</span>
                                <span class="badge border border-secondary text-secondary" id="worker_${i}_time">00:00</span>
                            </div>
                            <div class="flex-grow-1 overflow-hidden">
                                <div class="d-flex justify-content-between align-items-end mb-1">
                                    <div id="worker_${i}_name" class="text-truncate fw-bold text-muted" style="font-size: 13px;" title="Tài khoản">-</div>
                                    <div id="worker_${i}_status" class="text-truncate small text-muted text-end ms-2" style="font-size: 11px; min-width: 120px;">Đang rảnh...</div>
                                </div>
                                <div class="progress" style="height: 6px;">
                                    <div id="worker_${i}_progress" class="progress-bar progress-bar-striped progress-bar-animated bg-secondary" role="progressbar" style="width: 0%;"></div>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }
        container.innerHTML = html;
    },

    _updateWorkerTimers() {
        if (this.isParallelProcessing && this.globalStartTime) {
            const totalDiff = Math.floor((Date.now() - this.globalStartTime) / 1000);
            const totalMins = String(Math.floor(totalDiff / 60)).padStart(2, '0');
            const totalSecs = String(totalDiff % 60).padStart(2, '0');
            const totalUI = document.getElementById('header_sync_timer');
            if (totalUI) totalUI.innerHTML = `⏱ ${totalMins}:${totalSecs}`;
        }

        for (let i = 1; i <= this.MAX_WORKERS; i++) {
            const state = this.workerStates[i];
            if (state && state.startTime) {
                const diff = Math.floor((Date.now() - state.startTime) / 1000);
                const mins = String(Math.floor(diff / 60)).padStart(2, '0');
                const secs = String(diff % 60).padStart(2, '0');
                const timeUI = document.getElementById(`worker_${i}_time`);
                if (timeUI) timeUI.innerText = `${mins}:${secs}`;
            }
        }
    },

    async _startParallelSync() {
        if (this.props.resModel === 'marketing.sync.wizard' && !this.isParallelProcessing) {
            const root = this.model.root;
            const data = root.data;

            if (data.is_running && root.resId) {
                this.isParallelProcessing = true;
                this.resId = root.resId;

                this.globalStartTime = Date.now();

                this.tasks = JSON.parse(data.sync_plan || '[]');
                this.queue = [...this.tasks];

                this.totalAccounts = this.queue.length;
                this.completedAccounts = 0;

                const progressBar = document.getElementById('sync_progress_bar');
                if (progressBar) {
                    progressBar.innerText = `0/${this.totalAccounts} Tài khoản`;
                    progressBar.style.width = "0%";
                }

                const workers = [];
                const workerCount = Math.min(this.MAX_WORKERS, this.queue.length);
                for (let i = 1; i <= workerCount; i++) {
                    workers.push(this._runWorker(i));
                }

                await Promise.all(workers);

                // --- 1. CHỤP LẠI THỜI GIAN ---
                let finalTotalTimeText = '⏱ 00:00';
                const currentTotalUI = document.getElementById('header_sync_timer');
                if (currentTotalUI) {
                    finalTotalTimeText = currentTotalUI.innerText;
                }

                this.isParallelProcessing = false;

                const logContainer = document.querySelector('.ad_sync_logs_container');
                const finalLogs = logContainer ? logContainer.innerHTML : '';

                await this.orm.call('marketing.sync.wizard', 'action_post_final_log', [[this.resId]]);
                this.notification.add("Đồng bộ đa luồng hoàn tất!", { type: "success" });

                await this.orm.write('marketing.sync.wizard', [this.resId], {
                    is_running: false, is_finished: true, status_message: 'Hoàn tất!'
                });

                // Lệnh load này khiến Odoo OWL re-render toàn bộ Dialog
                await root.load();

                // --- 2. GỌI HÀM KHÓA GIAO DIỆN CHỐNG MẤT ĐỒNG HỒ ---
                this._lockHeaderUI(finalTotalTimeText);

                setTimeout(() => {
                    const restoredLog = document.querySelector('.ad_sync_logs_container');
                    if (restoredLog) {
                        restoredLog.innerHTML = finalLogs;
                        restoredLog.insertAdjacentHTML('beforeend', "<div class='text-success fs-6 fw-bold mt-3 text-center'>🎉 ĐÃ HOÀN TẤT TOÀN BỘ TIẾN TRÌNH!</div>");
                        restoredLog.scrollTop = restoredLog.scrollHeight;
                    }

                    const restoredProgress = document.getElementById('sync_progress_bar');
                    if (restoredProgress) {
                        restoredProgress.style.width = '100%';
                        restoredProgress.innerText = `${this.totalAccounts}/${this.totalAccounts} Tài khoản`;
                        restoredProgress.classList.remove('progress-bar-animated');
                    }

                    const statusMsg = document.getElementById('sync_status_text');
                    if (statusMsg) {
                        statusMsg.innerText = '✅ Tiến trình đồng bộ đã hoàn tất!';
                        statusMsg.className = "fw-bold fs-5 text-success";
                    }

                    for (let i = 1; i <= this.MAX_WORKERS; i++) {
                        const badgeUI = document.getElementById(`worker_${i}_badge`);
                        const statusUI = document.getElementById(`worker_${i}_status`);
                        const progressUI = document.getElementById(`worker_${i}_progress`);
                        const cardUI = document.getElementById(`worker_card_${i}`);

                        if (badgeUI) badgeUI.className = "badge text-bg-success mb-1";
                        if (statusUI) statusUI.innerText = "Hoàn thành nhiệm vụ";
                        if (progressUI) progressUI.style.width = "100%";
                        if (cardUI) cardUI.className = "card mb-2 bg-light border-success shadow-sm h-100";
                    }
                }, 150);
            }
        }
    },

    async _runWorker(workerId) {
        const cardUI = document.getElementById(`worker_card_${workerId}`);
        const badgeUI = document.getElementById(`worker_${workerId}_badge`);
        const nameUI = document.getElementById(`worker_${workerId}_name`);
        const statusUI = document.getElementById(`worker_${workerId}_status`);
        const timeUI = document.getElementById(`worker_${workerId}_time`);
        const progressUI = document.getElementById(`worker_${workerId}_progress`);

        while (this.queue.length > 0) {
            const accountDiscoveryTask = this.queue.shift();
            const displayAccName = accountDiscoveryTask.client_name || accountDiscoveryTask.client_data?.customerClient?.descriptiveName || accountDiscoveryTask.client_data?.name || `Tài khoản ${accountDiscoveryTask.account_id}`;

            this.workerStates[workerId] = { startTime: Date.now() };

            if (cardUI) {
                cardUI.className = "card mb-2 bg-white border-primary shadow-sm h-100";
                badgeUI.className = "badge text-bg-primary mb-1";
                nameUI.className = "text-truncate fw-bold text-primary";
                nameUI.innerText = displayAccName;
                statusUI.className = "text-truncate small text-dark text-end ms-2";
                statusUI.innerText = "🔍 Đang phân tích dữ liệu...";
                timeUI.className = "badge border border-primary text-primary";
                timeUI.innerText = "00:00";
                progressUI.className = "progress-bar progress-bar-striped progress-bar-animated bg-warning";
                progressUI.style.width = "10%";
            }

            try {
                const result = await this.orm.call(
                    'marketing.sync.wizard',
                    'action_process_chunk_parallel',
                    [[this.resId], accountDiscoveryTask]
                );

                this._appendLogToUI(result?.log_html);

                const accountChunks = result?.new_tasks || [];
                const totalChunks = accountChunks.length;

                if (totalChunks > 0) {
                    if (progressUI) progressUI.className = "progress-bar progress-bar-striped progress-bar-animated bg-primary";

                    for (let i = 0; i < totalChunks; i++) {
                        const chunk = accountChunks[i];

                        if (statusUI) {
                            statusUI.innerText = `📡 Quét ${chunk.start_date.substring(5)} → ${chunk.end_date.substring(5)} (${i + 1}/${totalChunks})`;
                        }
                        if (progressUI) {
                            const percent = Math.floor(((i + 1) / totalChunks) * 100);
                            progressUI.style.width = `${percent}%`;
                        }

                        const syncResult = await this.orm.call(
                            'marketing.sync.wizard',
                            'action_process_chunk_parallel',
                            [[this.resId], chunk]
                        );

                        this._appendLogToUI(syncResult?.log_html);
                    }
                } else {
                    if (progressUI) {
                        progressUI.className = "progress-bar bg-success";
                        progressUI.style.width = "100%";
                    }
                    if (statusUI) statusUI.innerText = "Đã cập nhật đầy đủ!";
                }

            } catch (err) {
                console.error(`Lỗi luồng ${workerId} tại tài khoản ${displayAccName}: `, err);
                if (statusUI) statusUI.innerText = "❌ Lỗi đồng bộ";
                if (progressUI) {
                    progressUI.className = "progress-bar bg-danger";
                    progressUI.style.width = "100%";
                }
            } finally {
                this.completedAccounts++;
                this._updateGlobalProgressBar();
                await new Promise(resolve => setTimeout(resolve, 300));
            }
        }

        this.workerStates[workerId] = null;
        if (cardUI) {
            cardUI.className = "card mb-2 bg-light border-secondary shadow-sm h-100";
            badgeUI.className = "badge text-bg-secondary mb-1";
            nameUI.className = "text-truncate fw-bold text-muted";
            nameUI.innerText = "-";
            statusUI.className = "text-truncate small text-muted text-end ms-2";
            statusUI.innerText = "Đang rảnh...";
            timeUI.className = "badge border border-secondary text-secondary";
            timeUI.innerText = "00:00";
            progressUI.className = "progress-bar bg-secondary";
            progressUI.style.width = "0%";
        }
    },

    _appendLogToUI(logHtml) {
        if (!logHtml) return;
        const logContainer = document.querySelector('.ad_sync_logs_container');
        if (logContainer) {
            logContainer.insertAdjacentHTML('beforeend', logHtml);
            logContainer.scrollTop = logContainer.scrollHeight;
        }
    },

    _updateGlobalProgressBar() {
        const progressPercent = Math.min((this.completedAccounts / this.totalAccounts) * 100, 100);
        const progressBar = document.getElementById('sync_progress_bar');
        if (progressBar) {
            progressBar.style.width = `${progressPercent}%`;
            progressBar.innerText = `${this.completedAccounts}/${this.totalAccounts} Tài khoản`;
        }
        const statusMsg = document.getElementById('sync_status_text');
        if (statusMsg) {
            statusMsg.innerText = `Đang đồng bộ ${this.completedAccounts}/${this.totalAccounts} Tài khoản con...`;
        }
    }
});