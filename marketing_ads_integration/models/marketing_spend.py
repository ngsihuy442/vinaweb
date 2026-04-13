from odoo import models, fields, api, _
import concurrent.futures
from odoo.exceptions import UserError
import logging
from markupsafe import Markup
from datetime import datetime, timedelta

_logger = logging.getLogger(__name__)

# --- Threading Workers (Defined outside class for Odoo Thread Safety) ---
def _fetch_google_ads_worker(client_id, client_name, common_headers, sync_query, ad_query):
    """ Isolated worker for Google Ads API - Zero ORM access """
    import requests
    import logging
    import time
    _th_logger = logging.getLogger(__name__)
    t_headers = common_headers.copy()
    # Note: common_headers already contains the correct login-customer-id (MCC ID)
    c_res, a_res = [], []
    success = False # Success Flag
    error_msg = ""  # Variable to store error for UI reporting
    
    c_url = f"https://googleads.googleapis.com/v20/customers/{client_id}/googleAds:search"
    
    # RETRY MECHANISM: Try up to 3 times for heavy historical queries
    max_retries = 3
    for attempt in range(max_retries):
        try:
            # Increased timeout to 60s for deep historical data
            c_resp = requests.post(c_url, headers=t_headers, json={'query': sync_query}, timeout=60)
            
            if c_resp.status_code == 200:
                c_res = c_resp.json().get('results', [])
                success = True 
                
                if c_res: # Optimization B: Fetch ads only if spend exists
                    a_resp = requests.post(c_url, headers=t_headers, json={'query': ad_query}, timeout=60)
                    if a_resp.status_code == 200:
                        a_res = a_resp.json().get('results', [])
                break # Exit retry loop on success
            else:
                error_msg = f"HTTP {c_resp.status_code}: {c_resp.text}"
                _th_logger.warning("Attempt %s failed for %s: %s", attempt + 1, client_id, error_msg)
                time.sleep(2) # Wait before retry
                
        except Exception as e:
            error_msg = f"Network Error/Timeout: {str(e)}"
            _th_logger.warning("Attempt %s Exception for %s: %s", attempt + 1, client_id, error_msg)
            time.sleep(2) # Wait before retry
            
    return (client_id, client_name, c_res, a_res, success, error_msg)

class MarketingSpend(models.Model):
    _name = 'marketing.spend'
    _description = 'Marketing Spend Record'
    _order = 'date desc'

    date = fields.Date(string='Date', required=True, default=fields.Date.context_today)
    campaign_id = fields.Many2one('utm.campaign', string='Campaign', required=True, ondelete='cascade')
    ad_account_id = fields.Many2one('marketing.ad.account', related='campaign_id.ad_account_id', store=True, string='Tài khoản Ads')
    platform = fields.Selection(related='campaign_id.ads_platform', store=True)
    owner_id = fields.Many2one('marketing.ad.account.owner', related='ad_account_id.owner_id', string='Chủ sở hữu', store=True)
    user_id = fields.Many2one('res.users', related='campaign_id.user_id', store=True, string='Marketer')
    amount = fields.Float(string='Spend Amount', required=True, digits=(16, 0))
    currency_id = fields.Many2one('res.currency', string='Currency', related='campaign_id.ad_account_id.currency_id', store=True)
    
    daily_leads = fields.Integer(string='Leads Created')
    clicks = fields.Integer(string='Clicks', default=0)
    impressions = fields.Integer(string='Impressions', default=0)
    cost_per_lead = fields.Float(compute='_compute_cpl', string='CPL', store=True, aggregator='avg', digits=(16, 0))
    
    active_post_ids = fields.Many2many(
        'marketing.ad.post', 
        compute='_compute_active_posts',
        string="Bài viết đang chạy"
    )

    @api.depends('campaign_id', 'date')
    def _compute_active_posts(self):
        for record in self:
            if record.campaign_id and record.date:
                # Tìm các bài viết có chi phí phát sinh thực tế trong ngày này
                ad_spends = self.env['marketing.ad.post.spend'].search([
                    ('ad_post_id.campaign_id', '=', record.campaign_id.id),
                    ('date', '=', record.date),
                    ('amount', '>', 0)
                ])
                posts = ad_spends.mapped('ad_post_id')
                
                # Nếu không có dữ liệu chi phí bài viết (vừa sync hoặc chưa chi tiết), 
                # fallback về các bài đang ACTIVE/ENABLED hiện tại
                if not posts:
                    posts = self.env['marketing.ad.post'].search([
                        ('campaign_id', '=', record.campaign_id.id),
                        ('status', 'in', ['ACTIVE', 'active', 'ENABLED', 'enabled'])
                    ])
                record.active_post_ids = posts
            else:
                record.active_post_ids = False

    @api.depends('amount', 'daily_leads')
    def _compute_cpl(self):
        for record in self:
            record.cost_per_lead = round(record.amount / record.daily_leads) if record.daily_leads else 0

    def action_sync_ads_data(self):
        """ Entry point for syncing. Syncs data for 'yesterday' and 'today' for all accounts """
        # 1. LOCK TOÀN CỤC: Ưu tiên tuyệt đối cho Wizard
        dead_line = datetime.now() - timedelta(minutes=15)
        active_wizards = self.env['marketing.sync.wizard'].search_count([
            ('is_running', '=', True),
            ('write_date', '>', dead_line)
        ])
        if active_wizards:
            _logger.info(">>> CRON: Phát hiện Wizard đang chạy. Dừng đồng bộ hôm nay.")
            return

        today = fields.Date.today().strftime('%Y-%m-%d')
        yesterday = (fields.Date.today() - timedelta(days=3)).strftime('%Y-%m-%d')
        accounts = self.env['marketing.ad.account'].search([('active', '=', True)])
        
        # 2. LOCK TÀI KHOẢN: Để Wizard biết Cron đang chạy ở tk nào (nếu cron chạy trước wizard)
        for acc in accounts:
            try:
                acc.write({'is_syncing': True})
                self.env.cr.commit()
                
                if acc.platform == 'facebook':
                    self._sync_facebook_ads_account(acc, yesterday, today)
                elif acc.platform == 'google':
                    self._sync_google_ads_account(acc, yesterday, today)
                
                acc.write({
                    'is_syncing': False,
                    'last_sync_time': fields.Datetime.now()
                })
                self.env.cr.commit()
                acc.message_post(body=f"✅ Auto Daily Sync completed for range: {yesterday} to {today}.")
            except Exception as e:
                acc.write({'is_syncing': False})
                self.env.cr.commit()
                acc.message_post(body=f"❌ Auto Daily Sync failed for range {yesterday}-{today}. Error: {e}")

    def _sync_facebook_ads_account(self, account, date_from, date_to=None, wizard=None):
        access_token = account.fb_access_token
        ad_account_id = account.fb_ad_account_id
        
        if not access_token or not ad_account_id:
            return

        import requests
        from datetime import datetime, timedelta
        
        # Facebook Insights has a 37-month (approx 1110 days) limit for the 'since' parameter
        # Error #3018: The start date of the time range cannot be beyond 37 months
        fb_limit_days = 1110
        today = fields.Date.today()
        requested_since = fields.Date.from_string(date_from)
        limit_date = today - timedelta(days=fb_limit_days)
        
        warning = None
        if requested_since < limit_date:
            date_from = fields.Date.to_string(limit_date)
            warning = f"⚠️ <b>Lưu ý giới hạn Facebook:</b> API Facebook chỉ cho phép truy xuất tối đa 37 tháng gần nhất. Khoảng thời gian đã được tự động điều chỉnh bắt đầu từ ngày {date_from}."
            _logger.warning("Facebook sync truncated for account %s: starting from %s.", account.name, date_from)

        if not date_to:
            date_to = date_from

        sync_logs_html = ""

        # Split into 45-day chunks to avoid 500 errors for long periods
        current_since = fields.Date.from_string(date_from)
        final_until = fields.Date.from_string(date_to)
        
        # Optimization F: Batch Create Spends
        batch_spend_vals = []
        batch_ad_spend_vals = []
        fb_success = True # Cờ trạng thái toàn cục cho Facebook
        
        # Optimization D: Lấy toàn bộ data hiện có đưa vào RAM (Memory Mapping) để tránh search trong loop
        # Điều này giúp giảm hàng nghìn truy vấn DB khi đồng bộ hàng loạt
        all_campaign_spends = self.search([
            ('date', '>=', date_from),
            ('date', '<=', date_to)
        ])
        spend_map = {(s.campaign_id.id, fields.Date.to_string(s.date)): s for s in all_campaign_spends}
        
        all_ad_spends = self.env['marketing.ad.post.spend'].search([
            ('date', '>=', date_from),
            ('date', '<=', date_to)
        ])
        ad_spend_map = {(s.ad_post_id.id, fields.Date.to_string(s.date)): s for s in all_ad_spends}

        try:
            while current_since <= final_until:
                current_until = min(current_since + timedelta(days=45), final_until)
                
                chunk_since_str = fields.Date.to_string(current_since)
                chunk_until_str = fields.Date.to_string(current_until)
                
                url = f"https://graph.facebook.com/v19.0/act_{ad_account_id}/insights"
                params = {
                    'access_token': access_token,
                    'level': 'campaign',
                    'fields': 'campaign_id,campaign_name,spend,inline_link_clicks,account_id',
                    'time_range': f'{{"since":"{chunk_since_str}","until":"{chunk_until_str}"}}',
                    'time_increment': 1,
                    'limit': 500
                }
                
                # Fetch status separately or use campaigns endpoint? 
                # Let's add status to fields if possible (v19 and later support some fields in insights)
                # Actually, status is not in insights. We'll fetch it from the campaign object later.

                campaign_data_cache = {}

                while url:
                    response = requests.get(url, params=params)
                    if response.status_code != 200:
                        _logger.error("Facebook API Error (%s): %s", response.status_code, response.text)
                        fb_success = False
                        break
                    
                    data = response.json()
                    insights = data.get('data', [])
                    
                    # Batch fetch campaign statuses for this page of insights to optimize performance
                    campaign_ids_to_fetch = list(set(i.get('campaign_id') for i in insights if i.get('campaign_id') not in campaign_data_cache))
                    if campaign_ids_to_fetch:
                        # We will use an internal cache attached to `self` to avoid re-fetching the same page in the same run
                        page_names_cache = getattr(self, '_fb_page_names_cache', {})
                        for i in range(0, len(campaign_ids_to_fetch), 50): # Facebook allows up to 50 IDs per request
                            batch_ids = campaign_ids_to_fetch[i:i+50]
                            try:
                                status_resp = requests.get(f"https://graph.facebook.com/v19.0/", params={
                                    'access_token': access_token,
                                    'ids': ','.join(batch_ids),
                                    'fields': 'effective_status,start_time,stop_time,ads{name,status,creative{name,thumbnail_url,body,effective_object_story_id,instagram_permalink_url,object_story_spec},insights.date_preset(maximum){inline_link_clicks,clicks}}'
                                })
                                if status_resp.status_code == 200:
                                    batch_data = status_resp.json()
                                    campaign_data_cache.update(batch_data)
                                    
                                    # Collect page_ids to fetch fanpage names
                                    page_ids_to_fetch = set()
                                    for camp_data in batch_data.values():
                                        for ad in camp_data.get('ads', {}).get('data', []):
                                            creative = ad.get('creative', {})
                                            story_id = creative.get('effective_object_story_id')
                                            page_id = None
                                            if story_id and '_' in story_id:
                                                page_id = story_id.split('_')[0]
                                            elif creative.get('object_story_spec') and creative['object_story_spec'].get('page_id'):
                                                page_id = creative['object_story_spec']['page_id']
                                            
                                            if page_id and page_id not in page_names_cache:
                                                page_ids_to_fetch.add(page_id)
                                else:
                                    error_msg = status_resp.text
                                    _logger.error("FB API Error for Campaign Batch: %s", error_msg)
                                    if wizard and hasattr(wizard, '_append_log'):
                                        wizard._append_log(f"<div class='text-danger'>❌ Lỗi tải thông tin Chiến dịch: {error_msg}</div>")
                                    continue
                                                
                                    if page_ids_to_fetch:
                                        try:
                                            # Using batch /?ids=.. request
                                            page_resp = requests.get("https://graph.facebook.com/v19.0/", params={
                                                'access_token': access_token,
                                                'ids': ','.join(page_ids_to_fetch),
                                                'fields': 'name'
                                            })
                                            if page_resp.status_code == 200:
                                                for pid, pdata in page_resp.json().items():
                                                    page_names_cache[pid] = pdata.get('name')
                                        except Exception as e:
                                            _logger.warning("Could not fetch page names: %s", e)
                                        
                                    self._fb_page_names_cache = page_names_cache
                            except Exception as e:
                                _logger.error("Error batch fetching FB campaign statuses: %s", e)

                    for insight in insights:
                        fb_campaign_id = insight.get('campaign_id')
                        spend_amount = float(insight.get('spend', 0.0))
                        clicks_data = insight.get('inline_link_clicks', [])
                        clicks = sum(int(c.get('value', 0)) for c in clicks_data) if isinstance(clicks_data, list) else int(clicks_data or 0)
                        impressions = int(insight.get('impressions', 0))
                        
                        campaign_name = insight.get('campaign_name', f'FB Campaign {fb_campaign_id}')
                        stat_date = insight.get('date_start')
                        
                        campaign = self.env['utm.campaign'].search([
                            ('ads_campaign_id', '=', fb_campaign_id),
                            ('ads_platform', '=', 'facebook')
                        ], limit=1)
                        
                        ads_status = 'unknown'
                        campaign_vals = {}
                        fb_campaign_info = campaign_data_cache.get(fb_campaign_id)
                        
                        if fb_campaign_info:
                            effective_status = fb_campaign_info.get('effective_status', '')
                            fb_status_map = {
                                'ACTIVE': 'active',
                                'PAUSED': 'paused',
                                'ARCHIVED': 'archived',
                                'DELETED': 'deleted',
                                'COMPLETED': 'completed',
                            }
                            ads_status = fb_status_map.get(effective_status, 'unknown')
                            
                            campaign_vals = {
                                'ads_status': ads_status,
                                'ads_stage_id': self.env['utm.campaign']._get_default_stage_for_status(ads_status),
                                'ads_start_date': fb_campaign_info.get('start_time', '')[:10] if fb_campaign_info.get('start_time') else False,
                                'ads_end_date': fb_campaign_info.get('stop_time', '')[:10] if fb_campaign_info.get('stop_time') else False,
                                'last_sync_time': fields.Datetime.now(),
                            }

                            if not campaign:
                                vals = {
                                    'name': campaign_name,
                                    'ads_campaign_id': fb_campaign_id,
                                    'ads_platform': 'facebook',
                                    'ad_account_id': account.id,
                                    'ads_status': ads_status,
                                    'oldest_spend_date': stat_date,
                                }
                                vals.update(campaign_vals)
                                campaign = self.env['utm.campaign'].create(vals)
                                sync_logs_html += f"<div class='text-success'>✅ Thêm mới chiến dịch: <b>{campaign_name}</b></div>"
                            else:
                                if not campaign.oldest_spend_date:
                                    campaign_vals['oldest_spend_date'] = stat_date
                                
                                campaign.write(campaign_vals)
                                sync_logs_html += f"<div class='text-primary'>🔄 Cập nhật chiến dịch: <b>{campaign_name}</b></div>"
                        
                        # Sync Ads (Posts)
                        if fb_campaign_info and 'ads' in fb_campaign_info:
                            for ad_data in fb_campaign_info['ads'].get('data', []):
                                creative = ad_data.get('creative', {})
                                ad_id = ad_data.get('id')
                                
                                # Prefer the live post URL if available
                                object_story_id = creative.get('effective_object_story_id')
                                insta_link = creative.get('instagram_permalink_url')
                                
                                if object_story_id:
                                    # Format is "PAGE_ID_POST_ID", we need to replace "_" with "/" for FB URL
                                    clean_story_id = object_story_id.replace('_', '/posts/')
                                    ad_link = f"https://www.facebook.com/{clean_story_id}"
                                elif insta_link:
                                    ad_link = insta_link
                                else:
                                    # Fallback to Ads Manager link
                                    ad_link = f"https://www.facebook.com/adsmanager/manage/ads?act={account.fb_ad_account_id}&selected_ad_ids={ad_id}"
                                
                                # Get Page ID & Name
                                page_id = None
                                if object_story_id and '_' in object_story_id:
                                    page_id = object_story_id.split('_')[0]
                                elif creative.get('object_story_spec') and creative['object_story_spec'].get('page_id'):
                                    page_id = creative['object_story_spec']['page_id']
                                    
                                page_names_cache = getattr(self, '_fb_page_names_cache', {})
                                page_name = page_names_cache.get(page_id) if page_id else False

                                # Get Ad Post Clicks & Impressions (Lifetime)
                                ad_insights = ad_data.get('insights', {}).get('data', [])
                                ad_clicks = 0
                                ad_impressions = 0
                                if ad_insights:
                                    first_insight = ad_insights[0]
                                    ad_clicks = int(first_insight.get('inline_link_clicks', 0) or first_insight.get('clicks', 0) or 0)
                                    ad_impressions = int(first_insight.get('impressions', 0) or 0)
                                    
                                ad_vals = {
                                    'name': ad_data.get('name'),
                                    'fb_ad_id': ad_id,
                                    'status': ad_data.get('status'),
                                    'thumbnail_url': creative.get('thumbnail_url'),
                                    'link_url': ad_link,
                                    'body': creative.get('body') or creative.get('name'),
                                    'page_id': page_id,
                                    'page_name': page_name,
                                    'clicks': ad_clicks,
                                    'impressions': ad_impressions,
                                    'campaign_id': campaign.id,
                                }
                                existing_ad = self.env['marketing.ad.post'].search([
                                    ('fb_ad_id', '=', ad_id),
                                    ('campaign_id', '=', campaign.id)
                                ], limit=1)
                                if existing_ad:
                                    existing_ad.write(ad_vals)
                                    sync_logs_html += f"<div class='text-secondary' style='margin-left:20px'>🔄 Cập nhật bài viết: {ad_data.get('name')} (Clicks: {ad_clicks})</div>"
                                else:
                                    self.env['marketing.ad.post'].create(ad_vals)
                                    sync_logs_html += f"<div class='text-success' style='margin-left:20px'>✨ Tìm thấy bài viết: {ad_data.get('name')} (Clicks: {ad_clicks})</div>"

                        # BẢO VỆ: Nếu vì lý do nào đó mà campaign vẫn trống (do DB trễ), thì bỏ qua dòng này
                        if not campaign or not campaign.id:
                            continue
                            
                        # Memory Map lookup for Facebook Campaign Spend (Optimization D)
                        s_key = (campaign.id, stat_date)
                        if s_key in spend_map:
                            if getattr(spend_map[s_key], 'write', False):
                                spend_map[s_key].write({
                                    'amount': spend_amount,
                                    'clicks': clicks,
                                    'impressions': impressions,
                                })
                        else:
                            batch_spend_vals.append({
                                'campaign_id': campaign.id,
                                'date': stat_date,
                                'amount': spend_amount,
                                'clicks': clicks,
                                'impressions': impressions,
                            })
                            spend_map[s_key] = True

                    # Fetch Daily Ad-Level Insights for the same period to populate ad details
                    # level=ad gives us exact numbers per ad per day
                    ad_insights_url = f"https://graph.facebook.com/v19.0/act_{ad_account_id}/insights"
                    ad_params = {
                        'access_token': access_token,
                        'level': 'ad',
                        'fields': 'ad_id,spend,inline_link_clicks,impressions',
                        'time_range': f'{{"since":"{chunk_since_str}","until":"{chunk_until_str}"}}',
                        'time_increment': 1,
                        'limit': 1000
                    }
                    while ad_insights_url:
                        ad_resp = requests.get(ad_insights_url, params=ad_params)
                        if ad_resp.status_code != 200: 
                            _logger.error("Facebook Ad Insights API Error: %s", ad_resp.text)
                            fb_success = False
                            break
                        ad_insights_data = ad_resp.json()
                        for ad_insight in ad_insights_data.get('data', []):
                            fb_ad_id = ad_insight.get('ad_id')
                            ad_date = ad_insight.get('date_start')
                            ad_spend = float(ad_insight.get('spend', 0.0))
                            ad_clicks_data = ad_insight.get('inline_link_clicks', [])
                            ad_clicks = sum(int(c.get('value', 0)) for c in ad_clicks_data) if isinstance(ad_clicks_data, list) else int(ad_clicks_data or 0)
                            ad_impressions = int(ad_insight.get('impressions', 0))
                            
                            # Memory Map lookup (Optimization D)
                            ad_post = self.env['marketing.ad.post'].search([('fb_ad_id', '=', fb_ad_id)], limit=1)
                            if ad_post:
                                ak = (ad_post.id, ad_date)
                                if ak in ad_spend_map:
                                    if getattr(ad_spend_map[ak], 'write', False):
                                        ad_spend_map[ak].write({
                                            'amount': ad_spend,
                                            'clicks': ad_clicks,
                                            'impressions': ad_impressions,
                                        })
                                else:
                                    batch_ad_spend_vals.append({
                                        'ad_post_id': ad_post.id,
                                        'date': ad_date,
                                        'amount': ad_spend,
                                        'clicks': ad_clicks,
                                        'impressions': ad_impressions,
                                    })
                                    ad_spend_map[ak] = True
                        
                        ad_insights_url = ad_insights_data.get('paging', {}).get('next')
                        ad_params = {}

                    if not fb_success: break
                    paging = data.get('paging', {})
                    url = paging.get('next')
                    params = {}

                current_since = current_until + timedelta(days=1)
        
            # Optimization F: Bulk Create
            if batch_spend_vals:
                self.create(batch_spend_vals)
            if batch_ad_spend_vals:
                self.env['marketing.ad.post.spend'].create(batch_ad_spend_vals)
        
            pass
                 
            # Update account sync range markers (CHỈ cập nhật nếu TOÀN BỘ tiến trình thành công)
            if fb_success:
                if not account.oldest_synced_date or fields.Date.from_string(date_from) < account.oldest_synced_date:
                    account.oldest_synced_date = date_from
                if not account.latest_synced_date or fields.Date.from_string(date_to) > account.latest_synced_date:
                    account.latest_synced_date = date_to

            if fb_success:
                sync_logs_html += f"<div class='text-success fw-bold' style='margin-top:10px'>✅ Hoàn tất Facebook: {getattr(account, 'name', '')}</div>"

            return warning, sync_logs_html
                
        except Exception as e:
            _logger.error("Error syncing Facebook Ads for account %s: %s", account.name, str(e))
            return str(e), sync_logs_html

    def _get_platform_oldest_date(self, account, clients=None):
        import requests
        oldest_date = None
        
        if account.platform == 'facebook' and account.fb_access_token and account.fb_ad_account_id:
            # 1. Thử lấy từ chi tiết tài khoản (nhanh nhất)
            url = f"https://graph.facebook.com/v19.0/{account.fb_ad_account_id}"
            params = {'access_token': account.fb_access_token, 'fields': 'created_time'}
            try:
                resp = requests.get(url, params=params)
                if resp.status_code == 200:
                    ct = resp.json().get('created_time')
                    if ct:
                        oldest_date = ct[:10]
            except Exception: pass

            # 2. Thử lấy từ Insights lịch sử cao nhất (để chính xác thời điểm có tiền)
            if not oldest_date:
                url = f"https://graph.facebook.com/v19.0/{account.fb_ad_account_id}/insights"
                params = {'access_token': account.fb_access_token, 'date_preset': 'maximum', 'fields': 'date_start', 'limit': 1}
                try:
                    resp = requests.get(url, params=params)
                    if resp.status_code == 200:
                        data = resp.json().get('data', [])
                        if data:
                            oldest_date = data[0].get('date_start')
                except Exception: pass
            
            # 3. Fallback: Lấy từ các Chiến dịch (như bản cũ)
            if not oldest_date:
                url = f"https://graph.facebook.com/v19.0/{account.fb_ad_account_id}/campaigns"
                params = {'access_token': account.fb_access_token, 'fields': 'start_time', 'limit': 100}
                try:
                    resp = requests.get(url, params=params)
                    if resp.status_code == 200:
                        for camp in resp.json().get('data', []):
                            st = camp.get('start_time')
                            if st:
                                d_str = st[:10]
                                if not oldest_date or d_str < oldest_date:
                                    oldest_date = d_str
                except Exception: pass

        elif account.platform == 'google':
            if not clients:
                clients = self._get_google_clients(account, gg_status_filter=None)
            mcc_id = account.parent_id.gg_customer_id.replace('-', '').strip() if not getattr(account, 'is_mcc', True) and account.parent_id else account.gg_customer_id.replace('-', '').strip()
            access_token = account._get_google_access_token()
            creds = account._get_google_credentials()
            headers = {
                'Authorization': f'Bearer {access_token}',
                'developer-token': creds.get('developer_token'),
                'login-customer-id': mcc_id
            }
            # Tìm ngày có chi phí cũ nhất theo Query tối ưu nhất (hỗ trợ bởi segments.date)
            from datetime import date
            today_str = date.today().strftime('%Y-%m-%d')
            query = f"SELECT segments.date, metrics.cost_micros FROM customer WHERE segments.date BETWEEN '2010-01-01' AND '{today_str}' AND metrics.cost_micros > 0 ORDER BY segments.date ASC LIMIT 1"
            
            for c in clients:
                c_id = str(c.get('customerClient', {}).get('id', ''))
                if not c_id: continue
                try:
                    url = f"https://googleads.googleapis.com/v20/customers/{c_id}/googleAds:search"
                    resp = requests.post(url, headers=headers, json={'query': query})
                    if resp.status_code == 200:
                        results = resp.json().get('results', [])
                        if results:
                            s_date = results[0].get('segments', {}).get('date')
                            if s_date:
                                if not oldest_date or s_date < oldest_date:
                                    oldest_date = s_date
                    else:
                        import logging
                        logging.getLogger(__name__).warning("Lỗi lấy ngày cũ nhất GG Ads: %s", resp.text)
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).error("Exception khi lấy ngày cũ nhất GG Ads: %s", str(e))
                    continue
                    
        return oldest_date

    def _get_google_clients(self, ad_account, gg_status_filter='ENABLED'):
        """ Extract the Discovery step. If ad_account is a sub-account, just return it. """
        if not getattr(ad_account, 'is_mcc', True):
            return [{'customerClient': {
                'id': ad_account.gg_customer_id,
                'descriptiveName': ad_account.name,
                'status': 'ENABLED'
            }}]

        import requests
        mcc_id = ad_account.gg_customer_id.replace('-', '').strip()
        access_token = ad_account._get_google_access_token()
        creds = ad_account._get_google_credentials()
        
        common_headers = {
            'Authorization': f'Bearer {access_token}',
            'developer-token': creds['developer_token'],
            'login-customer-id': mcc_id
        }
        
        discovery_url = f"https://googleads.googleapis.com/v20/customers/{mcc_id}/googleAds:search"
        status_condition = f" AND customer_client.status = '{gg_status_filter}'" if gg_status_filter else ""
        discovery_query = f"SELECT customer_client.id, customer_client.descriptive_name, customer_client.status FROM customer_client WHERE customer_client.manager = False{status_condition}"
        try:
            resp_discovery = requests.post(discovery_url, headers=common_headers, json={'query': discovery_query})
            if resp_discovery.status_code == 200:
                return resp_discovery.json().get('results', [])
            else:
                _logger.error("Google discovery failed: %s", resp_discovery.text)
        except Exception as e:
            _logger.error("Discovery error: %s", str(e))
        return []

    def _sync_google_ads_account(self, ad_account, start_date, end_date, cron=None, wizard=None, gg_status_filter='ENABLED', clients_chunk=None):
        """ Google Ads Sync Logic: Discovery & The Loop """
        import requests
        from datetime import datetime
        
        mcc_id = ad_account.parent_id.gg_customer_id.replace('-', '').strip() if not getattr(ad_account, 'is_mcc', True) and ad_account.parent_id else ad_account.gg_customer_id.replace('-', '').strip()
        access_token = ad_account._get_google_access_token()
        creds = ad_account._get_google_credentials()
        
        common_headers = {
            'Authorization': f'Bearer {access_token}',
            'developer-token': creds['developer_token'],
            'login-customer-id': mcc_id
        }

        status_map = {
            'ENABLED': 'active',
            'PAUSED': 'paused',
            'REMOVED': 'archived',
            'UNKNOWN': 'unknown',
            'UNSPECIFIED': 'unknown',
        }

        try:
            clients = clients_chunk if clients_chunk is not None else self._get_google_clients(ad_account, gg_status_filter)
            if not clients:
                _logger.warning("No clients to process for MCC %s", mcc_id)
                return

            # Trạm 3: Vòng lặp Gom tiền (The Loop & Save)
            # Optimization D: Lấy toàn bộ data hiện có đưa vào RAM (Memory Mapping) để tránh search trong loop
            # Điều này giúp giảm hàng nghìn truy vấn DB khi đồng bộ hàng loạt
            all_campaign_spends = self.search([
                ('date', '>=', start_date),
                ('date', '<=', end_date)
            ])
            spend_map = {(s.campaign_id.id, fields.Date.to_string(s.date)): s for s in all_campaign_spends}
            
            all_ad_spends = self.env['marketing.ad.post.spend'].search([
                ('date', '>=', start_date),
                ('date', '<=', end_date)
            ])
            ad_spend_map = {(s.ad_post_id.id, fields.Date.to_string(s.date)): s for s in all_ad_spends}

            # Common Queries
            sync_query = f"""
                SELECT campaign.id, campaign.name, campaign.status, campaign.start_date, campaign.end_date,
                       metrics.clicks, metrics.impressions, metrics.cost_micros, segments.date
                FROM campaign
                WHERE segments.date BETWEEN '{start_date}' AND '{end_date}' AND metrics.cost_micros > 0
            """
            ad_query_local = f"""
                SELECT campaign.id, ad_group_ad.ad.id, ad_group_ad.ad.name, ad_group_ad.ad.final_urls,
                       ad_group_ad.ad.type, ad_group_ad.status, metrics.clicks, metrics.impressions,
                       metrics.cost_micros, segments.date
                FROM ad_group_ad
                WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
            """
            
            # Prepare account list for fetching
            client_configs = []
            for client_data in clients:
                c_client = client_data.get('customerClient', {})
                if not c_client: continue
                child_id = str(c_client.get('id', ''))
                child_name = c_client.get('descriptiveName') or f"GG-{child_id}"
                client_configs.append((child_id, child_name))
            
            # --- Trạm 3: Multi-threading Fetching (Global Workers) ---
            fetched_payloads = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                futures = [executor.submit(_fetch_google_ads_worker, cid, cname, common_headers, sync_query, ad_query_local) 
                           for cid, cname in client_configs]
                for future in concurrent.futures.as_completed(futures):
                    result = future.result()
                    if result:
                        fetched_payloads.append(result)

            # Optimization F: Batch Create Spends
            batch_spend_vals = []
            batch_ad_spend_vals = []
            successful_client_ids = []
            sync_logs_html = ""

            # Optimization D: Pre-load campaigns for this account to avoid searching in loop
            all_target_account_ids = []
            if getattr(ad_account, 'is_mcc', True):
                 sub_accs = self.env['marketing.ad.account'].with_context(active_test=False).search([
                     ('parent_id', '=', ad_account.id)
                 ])
                 all_target_account_ids = sub_accs.ids + [ad_account.id]
            else:
                 all_target_account_ids = [ad_account.id]
            
            mcc_campaigns = self.env['utm.campaign'].search([
                ('ads_platform', '=', 'google'),
                ('ad_account_id', 'in', all_target_account_ids)
            ])
            campaign_map = {(c.ads_campaign_id, c.ad_account_id.id): c for c in mcc_campaigns}

            import psycopg2
            warning = None
            for client_id_raw, client_name_raw, c_results, a_results, success, error_msg in fetched_payloads:
                if success:
                    successful_client_ids.append(client_id_raw)
                else:
                    # Failure is logged via return warning
                    pass
                
                if not c_results: continue
                
                # Determine target ad account
                target_ad_account_id = ad_account.id
                if getattr(ad_account, 'is_mcc', True):
                    sub_acc = self.env['marketing.ad.account'].with_context(active_test=False).search([
                        ('gg_customer_id', '=', client_id_raw),
                        ('parent_id', '=', ad_account.id)
                    ], limit=1)
                    if sub_acc: target_ad_account_id = sub_acc.id

                for row in c_results:
                    campaign_data = row.get('campaign', {})
                    metrics_data = row.get('metrics', {})
                    segments_data = row.get('segments', {})
                    
                    gg_campaign_id = str(campaign_data.get('id'))
                    campaign_display_name = f"[{client_name_raw}] {campaign_data.get('name')}"
                    gg_status = campaign_data.get('status', 'UNKNOWN')
                    
                    spend_amount = float(metrics_data.get('costMicros', 0)) / 1000000.0
                    stat_date = segments_data.get('date')
                    
                    # Optimization D: Memory-mapped lookup for campaign
                    campaign = campaign_map.get((gg_campaign_id, target_ad_account_id))
                    
                    ads_status = status_map.get(gg_status, 'unknown')
                    campaign_vals = {
                        'ads_status': ads_status,
                        'ads_stage_id': self.env['utm.campaign']._get_default_stage_for_status(ads_status),
                        'ads_start_date': campaign_data.get('startDate'),
                        'ads_end_date': campaign_data.get('endDate') if campaign_data.get('endDate') != '2037-12-30' else False,
                        'ad_account_id': target_ad_account_id,
                    }
                    
                    if not campaign:
                        # FIX RẠN NỨT GIAO THOA: Dùng Savepoint để chống Race Condition khi 2 luồng cùng tạo 1 Campaign
                        try:
                            with self.env.cr.savepoint():
                                campaign = self.env['utm.campaign'].create(dict(campaign_vals, name=campaign_display_name, ads_campaign_id=gg_campaign_id, ads_platform='google'))
                                campaign_map[(gg_campaign_id, target_ad_account_id)] = campaign
                                sync_logs_html += f"<div class='text-success' style='margin-left:20px'>✨ Tìm thấy chiến dịch: {campaign_data.get('name')}</div>"
                        except psycopg2.IntegrityError:
                            # Luồng khác đã tạo trước ta, tìm lại và dùng tiếp
                            campaign = self.env['utm.campaign'].search([
                                ('ads_campaign_id', '=', gg_campaign_id),
                                ('ad_account_id', '=', target_ad_account_id)
                            ], limit=1)
                            if campaign:
                                campaign.write(campaign_vals)
                                campaign_map[(gg_campaign_id, target_ad_account_id)] = campaign
                    else:
                        campaign.write(campaign_vals)
                    
                    # BẢO VỆ: Nếu vì lý do nào đó mà campaign vẫn trống (do DB trễ), thì bỏ qua dòng này
                    if not campaign or not campaign.id:
                        continue

                    # Save daily spend (Optimization D)
                    s_key = (campaign.id, stat_date)
                    if s_key in spend_map:
                        if getattr(spend_map[s_key], 'write', False):
                            spend_map[s_key].write({'amount': spend_amount})
                    else:
                        v = {
                            'campaign_id': campaign.id, 
                            'date': stat_date, 
                            'amount': spend_amount,
                            'ad_account_id': target_ad_account_id
                        }
                        batch_spend_vals.append(v)
                        spend_map[s_key] = True

                # Process Ads
                for row in a_results:
                    ad_grp_ad = row.get('adGroupAd', {})
                    ad_data = ad_grp_ad.get('ad', {})
                    ad_id = str(ad_data.get('id', ''))
                    gg_camp_id = str(row.get('campaign', {}).get('id', ''))
                    seg_date = row.get('segments', {}).get('date')
                    
                    linked_campaign = campaign_map.get((gg_camp_id, target_ad_account_id))
                    if not linked_campaign: continue
                        
                    cost = float(row.get('metrics', {}).get('costMicros', 0)) / 1000000.0
                    
                    existing_ad = self.env['marketing.ad.post'].search([
                        ('gg_ad_id', '=', ad_id),
                        ('campaign_id', '=', linked_campaign.id)
                    ], limit=1)
                    
                    if not existing_ad:
                        # VÁ LỖI ABORTED: Dùng Savepoint khi tạo bài viết quảng cáo
                        try:
                            with self.env.cr.savepoint():
                                existing_ad = self.env['marketing.ad.post'].create({
                                    'name': ad_data.get('name', f"GG Ad ({ad_id})"),
                                    'gg_ad_id': ad_id,
                                    'status': ad_grp_ad.get('status', 'UNKNOWN'),
                                    'link_url': ad_data.get('finalUrls', [False])[0],
                                    'campaign_id': linked_campaign.id,
                                    'page_name': client_name_raw,
                                    'last_sync_time': fields.Datetime.now(),
                                })
                                sync_logs_html += f"<div class='text-muted small' style='margin-left:40px'>&rarr; Tìm thấy bài quảng cáo: {ad_data.get('name', f'GG Ad {ad_id}')}</div>"
                        except psycopg2.IntegrityError:
                            # Nếu luồng khác đã tạo trước 1 mili-giây, ta chỉ cần search lại là có!
                            existing_ad = self.env['marketing.ad.post'].search([
                                ('gg_ad_id', '=', ad_id),
                                ('campaign_id', '=', linked_campaign.id)
                            ], limit=1)
                    
                    ak = (existing_ad.id, seg_date)
                    if ak in ad_spend_map:
                        if getattr(ad_spend_map[ak], 'write', False):
                            ad_spend_map[ak].write({'amount': cost})
                    else:
                        v_as = {'ad_post_id': existing_ad.id, 'date': seg_date, 'amount': cost}
                        batch_ad_spend_vals.append(v_as)
                        ad_spend_map[ak] = True
            
            # Optimization F: Bulk Create
            if batch_spend_vals:
                self.create(batch_spend_vals)
            if batch_ad_spend_vals:
                self.env['marketing.ad.post.spend'].create(batch_ad_spend_vals)

            pass
                
            # ĐÃ SỬA: Cập nhật marker cho TẤT CẢ tài khoản đã quét qua THÀNH CÔNG
            all_scanned_acc_ids = []
            if getattr(ad_account, 'is_mcc', True):
                if clients_chunk:
                    # Nếu chạy theo nhóm nhỏ (từ Wizard/Chunking)
                    for c_data in clients_chunk:
                        cid = str(c_data.get('customerClient', {}).get('id', ''))
                        if cid in successful_client_ids:
                            sub = self.env['marketing.ad.account'].search([('gg_customer_id', '=', cid), ('parent_id', '=', ad_account.id)], limit=1)
                            if sub: all_scanned_acc_ids.append(sub.id)
                else:
                    # Nếu chạy quét toàn bộ MCC (từ Cron/Today Sync - clients_chunk is None)
                    for c_data in (clients or []):
                        cid = str(c_data.get('customerClient', {}).get('id', ''))
                        if cid in successful_client_ids:
                            sub = self.env['marketing.ad.account'].search([('gg_customer_id', '=', cid), ('parent_id', '=', ad_account.id)], limit=1)
                            if sub: all_scanned_acc_ids.append(sub.id)

                for p_acc_id in set(all_scanned_acc_ids):
                    acc_record = self.env['marketing.ad.account'].browse(p_acc_id)
                    if not acc_record.oldest_synced_date or fields.Date.from_string(start_date) < acc_record.oldest_synced_date:
                        acc_record.oldest_synced_date = start_date
                    if not acc_record.latest_synced_date or fields.Date.from_string(end_date) > acc_record.latest_synced_date:
                        acc_record.latest_synced_date = end_date
            else:
                # Tài khoản đơn lẻ (Cần kiểm tra Success Flag để tránh mất dữ liệu khi sập mạng)
                cid_raw = ad_account.gg_customer_id.replace('-', '').strip() if ad_account.gg_customer_id else ''
                if cid_raw in successful_client_ids:
                    if not ad_account.oldest_synced_date or fields.Date.from_string(start_date) < ad_account.oldest_synced_date:
                        ad_account.oldest_synced_date = start_date
                    if not ad_account.latest_synced_date or fields.Date.from_string(end_date) > ad_account.latest_synced_date:
                        ad_account.latest_synced_date = end_date

            if success:
                sync_logs_html += f"<div class='text-success fw-bold' style='margin-top:10px'>✅ Hoàn tất Google MCC/Ads: {getattr(ad_account, 'name', '')}</div>"

            return warning, sync_logs_html
            
        except Exception as e:
            _logger.error("Error syncing Google Ads for account %s: %s", getattr(ad_account, 'name', 'Unknown'), str(e))
            return str(e), sync_logs_html

    def _calculate_missing_date_ranges(self, request_start, request_end, synced_start, synced_end):
        """
        Optimization G: Tính toán các khoảng thời gian bị thiếu (Gap) dựa trên ngày đồng bộ cũ nhất và mới nhất.
        Giúp tiết kiệm tài nguyên API bằng cách bỏ qua các vùng dữ liệu đã cố định trong quá khứ.
        """
        from datetime import datetime, timedelta
        if not request_start or not request_end: return []
        
        req_start = fields.Date.from_string(request_start)
        req_end = fields.Date.from_string(request_end)
        
        if not synced_start or not synced_end:
            return [(request_start, request_end)]
            
        synced_start_date = fields.Date.from_string(synced_start)
        synced_end_date = fields.Date.from_string(synced_end)
        
        # Lùi lại 3 ngày để cover phần Google update lại tiền click ảo (Click Fraud)
        synced_end_adjusted = synced_end_date - timedelta(days=3)

        ranges = []
        
        # 1. Kiểm tra phần bị thiếu ở quá khứ (Phía Trái)
        if req_start < synced_start_date:
            end_left = min(req_end, synced_start_date - timedelta(days=1))
            ranges.append((fields.Date.to_string(req_start), fields.Date.to_string(end_left)))
            
        # 2. Kiểm tra phần bị thiếu ở hiện tại/tương lai (Phía Phải)
        if req_end > synced_end_adjusted:
            start_right = max(req_start, synced_end_adjusted + timedelta(days=1))
            if start_right <= req_end:
                ranges.append((fields.Date.to_string(start_right), fields.Date.to_string(req_end)))
                
        return ranges
