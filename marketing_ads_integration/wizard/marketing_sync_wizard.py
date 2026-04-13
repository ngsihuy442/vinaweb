from odoo import models, fields, api, _
from datetime import timedelta
import logging
import json
from markupsafe import Markup


_logger = logging.getLogger(__name__)

class MarketingSyncWizard(models.TransientModel):
    _name = 'marketing.sync.wizard'
    _description = 'Marketing Sync Wizard'

    # Thay đổi thành Many2many để hỗ trợ chọn nhiều tài khoản
    account_ids = fields.Many2many('marketing.ad.account', string='Tài khoản Quảng cáo', required=True)
    
    sync_type = fields.Selection([
        ('custom', 'Tùy chỉnh'),
        ('15days', '15 Ngày gần nhất'),
        ('1month', '1 Tháng qua'),
        ('1year', '1 Năm qua'),
        ('3years', '3 Năm qua'),
        ('5years', '5 Năm qua'),
        ('all', 'Đồng bộ toàn bộ lịch sử'),
        ('missing', 'Chắp vá dữ liệu (Các ngày còn thiếu trong 90 ngày)'),
    ], string='Khoảng thời gian', default='custom', required=True)
    date_from = fields.Date(string='Date From', default=lambda self: fields.Date.context_today(self))
    date_to = fields.Date(string='Date To', default=lambda self: fields.Date.context_today(self))

    # Google specific filters
    has_google_mcc = fields.Boolean(compute='_compute_has_google_mcc')
    gg_sync_status = fields.Selection([
        ('ENABLED', 'Chỉ tài khoản Đang chạy (Enabled)'),
        ('PAUSED', 'Tạm dừng (Paused)'),
        ('CANCELED', 'Đã hủy (Canceled)'),
        ('SUSPENDED', 'Bị đình chỉ (Suspended)'),
        ('CLOSED', 'Đã đóng (Closed)'),
        ('REMOVED', 'Đã xóa (Removed)'),
        ('ALL', 'Đồng bộ TẤT CẢ')
    ], string='Trạng thái TK Google Ads', default='ENABLED', required=True)

    # Progress tracking - Theo thời gian (Chunks)
    progress = fields.Float(string='Tiến độ Dữ liệu', default=0.0)
    status_message = fields.Char(string='Trạng thái Dữ liệu', default='Chờ bắt đầu...')
    
    # Progress tracking - Theo Tài khoản (Thanh thứ 2)
    account_progress = fields.Float(string='Tiến độ Tài khoản', default=0.0)
    account_status_message = fields.Char(string='Trạng thái Tài khoản', default='')

    is_running = fields.Boolean(default=False)
    current_step = fields.Integer(default=0)
    total_steps = fields.Integer(default=0)
    sync_plan = fields.Text(string='Sync Plan JSON')
    sync_logs = fields.Text(string='Sync Logs Temporary')
    sync_details = fields.Html(string='Nhật ký Mới Cập Nhật', sanitize=False)
    show_detailed_logs = fields.Boolean(string="Hiển thị Log chi tiết", default=True)
    is_finished = fields.Boolean(default=False)

    @api.depends('account_ids')
    def _compute_has_google_mcc(self):
        for rec in self:
            rec.has_google_mcc = any(a.platform == 'google' and getattr(a, 'is_mcc', False) for a in rec.account_ids)

    def _append_log(self, html_msg):
        self.ensure_one()
        if not self.show_detailed_logs:
            return
        
        current = self.sync_details or ""
        import re
        if current:
            current = re.sub(r'<script.*?>.*?</script>', '', current, flags=re.DOTALL)
        
        scroll_code = f"_{self.id}_{fields.Datetime.now().microsecond}"
        autoscroll_script = f"""
        <script id='scr_{scroll_code}'>
            (function() {{
                var container = document.querySelector('.ad_sync_logs_container');
                if (container) {{
                    container.scrollTop = container.scrollHeight;
                }}
            }})();
        </script>
        """
        self.sync_details = current + html_msg + autoscroll_script

    def action_sync(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        
        # Bước 1: Khai phá toàn bộ danh sách tài khoản (Instant)
        client_list_with_acc = []
        for acc in self.account_ids:
            if acc.platform == 'google':
                if getattr(acc, 'is_mcc', False):
                    gg_status = self.gg_sync_status if self.gg_sync_status != 'ALL' else None
                    clients = self.env['marketing.spend']._get_google_clients(acc, gg_status)
                else:
                    cid = acc.gg_customer_id.replace('-', '').strip() if acc.gg_customer_id else ''
                    clients = [{'customerClient': {'id': cid, 'descriptiveName': acc.name, 'status': getattr(acc, 'gg_status', 'ENABLED')}}]
            else: # Facebook
                clients = [{'is_fb': True, 'name': acc.name}]

            for c in clients:
                client_list_with_acc.append({
                    'type': 'discovery',
                    'account_id': acc.id,
                    'client_data': c,
                    'platform': acc.platform
                })

        total_steps = len(client_list_with_acc)
        
        # NGĂN CHẶN XUNG ĐỘT: Tạm dừng Cron Job tự động khi Wizard đang chạy
        cron = self.env.ref('marketing_ads_integration.ir_cron_sync_ads_data', raise_if_not_found=False)
        if cron and cron.active:
            cron.write({'active': False})
            _logger.info(">>> Đã tạm dừng Cron Job để ưu tiên Wizard đồng bộ lịch sử.")

        self.write({
            'is_running': True,
            'is_finished': False,
            'total_steps': total_steps,
            'current_step': 0,
            'sync_plan': json.dumps(client_list_with_acc),
            'sync_logs': '',
            'sync_details': "<div class='text-primary fw-bold'>🚀 Bắt đầu tiến trình đồng bộ...</div>",
            'status_message': 'Bắt đầu khởi khởi động...',
            'account_status_message': f'Khởi tạo đồng bộ {total_steps} tài khoản...',
            'progress': 0.0,
            'account_progress': 0.0,
        })
        _logger.info("Sync Wizard: Prepared %s discovery chunks", total_steps)
        
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_process_chunk_parallel(self, chunk):
        """ Hàm xử lý Đa luồng: Trở thành Stateless, 100% chạy trên RAM, KHÔNG KHÓA DB """
        self.ensure_one()
        
        # 1. KHÔNG CẦN ĐỌC DB NỮA
        platform = chunk.get('platform')
        account = self.env['marketing.ad.account'].browse(chunk.get('account_id'))
        client_data = chunk.get('client_data')
        
        log_html = ""

        # ==========================================
        # CASE 1: DISCOVERY (Phân tích lịch sử)
        # ==========================================
        if chunk.get('type') == 'discovery':
            client_name = account.name
            target_acc = account
            if platform == 'google':
                client_name = client_data.get('customerClient', {}).get('descriptiveName', account.name)
                if getattr(account, 'is_mcc', False):
                    client_id = str(client_data.get('customerClient', {}).get('id', ''))
                    sub_acc = self.env['marketing.ad.account'].search([('gg_customer_id', '=', client_id), ('parent_id', '=', account.id)], limit=1)
                    if sub_acc: target_acc = sub_acc
            
            log_html += f"<div class='text-primary fw-bold'>🔍 Đang phân tích: {client_name}</div>"
            
            try:
                oldest_date_found = False
                if target_acc.oldest_spend_date:
                    oldest_date_found = fields.Date.to_string(target_acc.oldest_spend_date)
                else:
                    oldest_date_found = self.env['marketing.spend']._get_platform_oldest_date(target_acc, [client_data] if platform == 'google' else None)
                    if oldest_date_found:
                        # Bỏ qua ORM, dùng SQL Update để tránh lỗi Concurrent Update
                        self.env.cr.execute(
                            "UPDATE marketing_ad_account SET oldest_spend_date = %s WHERE id = %s AND (oldest_spend_date IS NULL OR oldest_spend_date > %s)",
                            (oldest_date_found, target_acc.id, oldest_date_found)
                        )
                        self.env.cr.commit()

                today = fields.Date.context_today(self)
                date_from = self.date_from
                date_to = self.date_to
                fb_limit_date = today - timedelta(days=1110)
                
                if self.sync_type == '15days': date_from = today - timedelta(days=15)
                elif self.sync_type == '1month': date_from = today - timedelta(days=30)
                elif self.sync_type == '1year': date_from = today - timedelta(days=365)
                elif self.sync_type == '3years': date_from = fb_limit_date
                elif self.sync_type == '5years': date_from = today - timedelta(days=365 * 5)
                elif self.sync_type == 'all':
                    if oldest_date_found: date_from = fields.Date.from_string(oldest_date_found)
                    elif platform == 'facebook': date_from = fb_limit_date
                    else: date_from = today - timedelta(days=30)

                if oldest_date_found:
                    old_date_obj = fields.Date.from_string(oldest_date_found)
                    if not date_from or old_date_obj > date_from: date_from = old_date_obj
                
                if platform == 'facebook' and date_from < fb_limit_date: date_from = fb_limit_date

                sync_ranges_raw = self.env['marketing.spend']._calculate_missing_date_ranges(
                    fields.Date.to_string(date_from), fields.Date.to_string(date_to),
                    target_acc.oldest_synced_date, target_acc.latest_synced_date
                )
                sync_ranges = [(fields.Date.from_string(r[0]), fields.Date.from_string(r[1])) for r in sync_ranges_raw]
                if self.sync_type == 'missing': sync_ranges = [(today - timedelta(days=90), today)]

                injected_chunks = []
                for s_range, e_range in sync_ranges:
                    curr = s_range
                    while curr <= e_range:
                        mid_end = curr + timedelta(days=90)
                        end = mid_end if mid_end < e_range else e_range
                        injected_chunks.append({
                            'type': 'sync',
                            'account_id': account.id,
                            'platform': platform,
                            'client_data': client_data,
                            'client_name': client_name,
                            'start_date': fields.Date.to_string(curr),
                            'end_date': fields.Date.to_string(end),
                        })
                        curr = end + timedelta(days=1)
                
                if injected_chunks:
                    log_html += f"<div class='text-muted small' style='margin-left:20px'>&rarr; Đã lập lịch {len(injected_chunks)} lượt tải dữ liệu cho {client_name}</div>"
                    return {'success': True, 'log_html': log_html, 'type': 'discovery', 'new_tasks': injected_chunks}
                else:
                    return {'success': True, 'log_html': log_html, 'type': 'discovery', 'new_tasks': []}

            except Exception as e:
                log_html += f"<div class='text-danger small'>❌ Lỗi Discovery {client_name}: {str(e)}</div>"
                return {'success': False, 'log_html': log_html, 'type': 'discovery'}

        # ==========================================
        # CASE 2: SYNC (Đồng bộ)
        # ==========================================
        start_str = chunk.get('start_date')
        end_str = chunk.get('end_date')
        client_name = chunk.get('client_name')
        
        log_html += f"<div class='text-muted' style='margin-top:2px;'>📡 Đang quét <b>{client_name}</b> ({start_str} &rarr; {end_str})...</div>"
        
        try:
            warning = None
            extra_logs = ""
            if platform == 'facebook':
                warning, extra_logs = self.env['marketing.spend']._sync_facebook_ads_account(account, start_str, end_str, wizard=False)
            elif platform == 'google':
                st = self.gg_sync_status if self.gg_sync_status != 'ALL' else None
                warning, extra_logs = self.env['marketing.spend']._sync_google_ads_account(
                    account, start_str, end_str, wizard=False, gg_status_filter=st, clients_chunk=[client_data]
                )
            
            if extra_logs:
                log_html += extra_logs

            # 3. GHI LOG BẰNG 1 LỆNH ATOMIC (Tránh đọc trước khi ghi)
            if warning:
                log_html += f"<div class='text-warning small'>{warning}</div>"
                warning_with_pipe = "|" + warning
                # Lệnh nối chuỗi SQL này không cần khóa bảng, tự động luồn lách siêu nhanh
                self.env.cr.execute(
                    "UPDATE marketing_sync_wizard SET sync_logs = COALESCE(sync_logs, '') || %s WHERE id = %s", 
                    (warning_with_pipe, self.id)
                )
                self.env.cr.commit()
            
            return {'success': True, 'log_html': log_html, 'type': 'sync'}
            
        except Exception as e:
            log_html += f"<div class='text-danger'>❌ Lỗi đồng bộ {client_name}: {str(e)}</div>"
            _logger.error("Sync Parallel Error: %s", str(e))
            return {'success': False, 'log_html': log_html, 'type': 'sync'}

    def action_post_final_log(self):
        self.ensure_one()
        if not self.account_ids:
            return
        
        # 1. Thu bài (log)
        log_messages = []
        if self.sync_logs:
            unique_logs = list(dict.fromkeys(self.sync_logs.split('|')))
            log_messages.extend(unique_logs)
        
        import datetime
        now = datetime.datetime.now()
        now_str = now.strftime('%d/%m/%Y %H:%M:%S')
        summary = Markup("✅ <b>Đồng bộ hoàn tất lúc %s</b>") % now_str
        
        if log_messages:
            full_body = Markup("%s<br/><ul>") % summary
            for msg in log_messages:
                full_body += Markup("<li>%s</li>") % msg
            full_body += Markup("</ul>")
        else:
            full_body = summary
 
        # 2. Cập nhật và Ghi vào Chatter của TỪNG tài khoản
        for account in self.account_ids:
            # Ghi Log
            account.message_post(body=full_body)
            # Cập nhật mốc thời gian hoàn tất
            account.write({'last_sync_time': fields.Datetime.now()})
 
        # 3. KHÔI PHỤC: Kích hoạt lại Cron Job tự động khi Wizard đã xong
        cron = self.env.ref('marketing_ads_integration.ir_cron_sync_ads_data', raise_if_not_found=False)
        if cron and not cron.active:
            cron.write({'active': True})
            _logger.info(">>> Đã kích hoạt lại Cron Job sau khi Wizard hoàn tất.")
 
        return True
