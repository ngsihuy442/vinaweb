from odoo import models, fields, api, _

class MarketingCampaignStage(models.Model):
    _name = 'marketing.campaign.stage'
    _description = 'Campaign Stage'
    _order = 'sequence, id'

    name = fields.Char(string='Stage Name', required=True, translate=True)
    sequence = fields.Integer(default=10)
    ads_status = fields.Selection([
        ('active', 'Đang hoạt động'),
        ('paused', 'Tạm dừng'),
        ('completed', 'Đã kết thúc'),
        ('archived', 'Đã lưu trữ'),
        ('deleted', 'Đã xóa'),
        ('unknown', 'Không xác định'),
    ], string='Ads Status')

class UtmCampaign(models.Model):
    _name = 'utm.campaign'
    _inherit = ['utm.campaign', 'mail.thread', 'mail.activity.mixin']

    ads_campaign_id = fields.Char(string='Ads Campaign ID', tracking=True)
    ads_platform = fields.Selection([
        ('facebook', 'Facebook'),
        ('google', 'Google Ads'),
        ('tiktok', 'TikTok'),
        ('unknown', 'Unknown'),
    ], string='Nền tảng Ads', default='unknown', tracking=True)
    
    ads_status = fields.Selection([
        ('active', 'Đang hoạt động'),
        ('paused', 'Tạm dừng'),
        ('completed', 'Đã kết thúc'),
        ('archived', 'Đã lưu trữ'),
        ('deleted', 'Đã xóa'),
        ('unknown', 'Không xác định'),
    ], string='Trạng thái Ads', default='unknown', tracking=True)

    ads_stage_id = fields.Many2one(
        'marketing.campaign.stage', 
        string='Giai đoạn Ads', 
        group_expand='_read_group_stage_ids',
        tracking=True,
        compute='_compute_ads_stage_id',
        store=True,
        readonly=False,
        ondelete='set null'
    )

    ad_account_id = fields.Many2one('marketing.ad.account', string='Ad Account', tracking=True)
    user_id = fields.Many2one('res.users', string='Marketer', tracking=True, default=lambda self: self.env.user)
    spend_ids = fields.One2many('marketing.spend', 'campaign_id', string='Daily Spends')
    ad_post_ids = fields.One2many('marketing.ad.post', 'campaign_id', string='Bài viết quảng cáo')
    
    currency_id = fields.Many2one('res.currency', string='Currency', related='ad_account_id.currency_id', store=True)
    total_spend = fields.Float(compute='_compute_marketing_stats', string='Total Spend', store=True, digits=(16, 0))
    total_leads = fields.Integer(string='Total Leads', compute='_compute_marketing_stats', store=True)
    total_clicks = fields.Integer(string='Total Clicks', compute='_compute_marketing_stats', store=True)
    total_impressions = fields.Integer(string='Total Impressions', compute='_compute_marketing_stats', store=True)
    ads_total_cost = fields.Float(string='Tổng chi phí', compute='_compute_marketing_stats', store=True, digits=(16, 0))
    ads_daily_cost = fields.Float(string='Chi phí hàng ngày', compute='_compute_marketing_stats', store=True, digits=(16, 0))
    link_url = fields.Char(string='Xem Link', compute='_compute_link_url')
    
    oldest_spend_date = fields.Date(string='Thời gian có chi phí lâu nhất', tracking=True)
    last_sync_time = fields.Datetime(string='Lần đồng bộ gần nhất', tracking=True)
    
    color = fields.Integer(string='Color Index')
    priority = fields.Selection([
        ('0', 'Low'),
        ('1', 'Normal'),
        ('2', 'High'),
        ('3', 'Very High'),
    ], string='Priority', default='0')

    # New fields for posts and notifications
    ad_posts_count = fields.Integer(string='Số bài viết', compute='_compute_ad_posts_count', store=True)
    ad_notifications_count = fields.Integer(string='Số thông báo', default=0, tracking=True)
    
    # Date tracking
    ads_start_date = fields.Date(string='Ngày bắt đầu', tracking=True)
    ads_end_date = fields.Date(string='Ngày kết thúc', tracking=True)
    ads_running_days = fields.Integer(string='Số ngày chạy', compute='_compute_ads_running_days', store=True)

    @api.depends('ads_start_date', 'ads_end_date', 'ads_status')
    def _compute_ads_running_days(self):
        for campaign in self:
            if campaign.ads_start_date:
                end_date = campaign.ads_end_date or fields.Date.today()
                delta = end_date - campaign.ads_start_date
                campaign.ads_running_days = delta.days + 1
            else:
                campaign.ads_running_days = 0

    @api.depends('ads_status')
    def _compute_ads_stage_id(self):
        for campaign in self:
            if campaign.ads_status:
                stage = self.env['marketing.campaign.stage'].search([('ads_status', '=', campaign.ads_status)], limit=1)
                if not stage:
                    # Create stage automatically if it doesn't exist (Safer approach)
                    stage = self._ensure_stage_exists(campaign.ads_status)
                campaign.ads_stage_id = stage
            else:
                campaign.ads_stage_id = self.env['marketing.campaign.stage'].search([('ads_status', '=', 'unknown')], limit=1)

    def _ensure_stage_exists(self, status_code):
        selection_dict = dict(self._fields['ads_status'].selection)
        stage_name = selection_dict.get(status_code, 'Mới')
        
        order_map = {
            'active': 10,
            'paused': 20,
            'completed': 30,
            'archived': 40,
            'deleted': 50,
            'unknown': 60,
        }
        
        stage = self.env['marketing.campaign.stage'].search([('ads_status', '=', status_code)], limit=1)
        if not stage:
            stage = self.env['marketing.campaign.stage'].create({
                'name': stage_name,
                'ads_status': status_code,
                'sequence': order_map.get(status_code, 100),
            })
        return stage

    @api.model
    def _read_group_stage_ids(self, stages, domain, order=None, **kwargs):
        # This ensures all stages are shown in the Kanban view even if empty
        search_order = order or 'sequence asc, id asc'
        return self.env['marketing.campaign.stage'].search([], order=search_order)

    @api.model
    def _get_default_stage_for_status(self, status):
        """Find or create a stage based on the platform status"""
        if not status:
            return False
            
        status_name_map = {
            'active': 'Đang hoạt động',
            'paused': 'Tạm dừng',
            'archived': 'Đã lưu trữ',
            'deleted': 'Đã xóa',
            'completed': 'Đã kết thúc',
            'unknown': 'Không xác định'
        }
        
        target_name = status_name_map.get(status, 'Mới')
        stage = self.env['marketing.campaign.stage'].search([('name', '=', target_name)], limit=1)
        if not stage:
            stage = self.env['marketing.campaign.stage'].create({'name': target_name})
        return stage.id

    def action_view_ad_account(self):
        self.ensure_one()
        if not self.ad_account_id:
            return
        return {
            'name': 'Ad Account',
            'type': 'ir.actions.act_window',
            'res_model': 'marketing.ad.account',
            'res_id': self.ad_account_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_ads(self):
        self.ensure_one()
        return {
            'name': 'Bài viết quảng cáo',
            'type': 'ir.actions.act_window',
            'res_model': 'marketing.ad.post',
            'view_mode': 'list,form',
            'domain': [('campaign_id', '=', self.id)],
            'context': {'default_campaign_id': self.id},
        }

    def action_view_leads(self):
        self.ensure_one()
        return {
            'name': 'Leads từ quảng cáo',
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'view_mode': 'list,kanban,form',
            'domain': [('campaign_id', '=', self.id)],
            'context': {'default_campaign_id': self.id},
        }

    def action_view_ads_spends(self):
        self.ensure_one()
        return {
            'name': 'Chi tiết chi phí Ads',
            'type': 'ir.actions.act_window',
            'res_model': 'marketing.spend',
            'view_mode': 'list,pivot,graph,form',
            'domain': [('campaign_id', '=', self.id)],
            'context': {'default_campaign_id': self.id},
        }

    @api.depends('ad_post_ids')
    def _compute_ad_posts_count(self):
        for campaign in self:
            campaign.ad_posts_count = len(campaign.ad_post_ids)

    @api.depends('spend_ids', 'spend_ids.amount', 'spend_ids.clicks', 'spend_ids.impressions')
    def _compute_marketing_stats(self):
        for campaign in self:
            # Sum stats from daily spend records
            spends = campaign.spend_ids
            campaign.total_spend = round(sum(spends.mapped('amount')))
            campaign.ads_total_cost = campaign.total_spend
            
            # Daily cost is the latest sync amount
            latest_spend = spends.sorted('date', reverse=True)[:1]
            campaign.ads_daily_cost = latest_spend.amount if latest_spend else 0.0
            
            campaign.total_clicks = sum(spends.mapped('clicks'))
            campaign.total_impressions = sum(spends.mapped('impressions'))
            
            # Count leads linked to this campaign
            campaign.total_leads = self.env['crm.lead'].search_count([('campaign_id', '=', campaign.id)])

    @api.depends('ads_platform', 'ads_campaign_id', 'ad_account_id')
    def _compute_link_url(self):
        for campaign in self:
            if not campaign.ads_campaign_id or not campaign.ad_account_id:
                campaign.link_url = False
                continue
                
            if campaign.ads_platform == 'facebook':
                acc_id = campaign.ad_account_id.fb_ad_account_id
                campaign.link_url = f"https://www.facebook.com/adsmanager/manage/campaigns?act={acc_id}&selected_campaign_ids={campaign.ads_campaign_id}"
            elif campaign.ads_platform == 'google' and campaign.ad_account_id.gg_customer_id:
                customer_id = campaign.ad_account_id.gg_customer_id.replace('-', '')
                campaign.link_url = f"https://ads.google.com/aw/campaigns?ocid={customer_id}&campaignId={campaign.ads_campaign_id}"
            else:
                campaign.link_url = False

class MarketingAdPost(models.Model):
    _name = 'marketing.ad.post'
    _description = 'Marketing Ad / Post'
    _order = 'ads_daily_cost desc, name'

    name = fields.Char(string='Tên Quảng cáo / Bài viết')
    fb_ad_id = fields.Char(string='Facebook Ad ID')
    gg_ad_id = fields.Char(string='Google Ad ID')
    status = fields.Char(string='Trạng thái')
    thumbnail_url = fields.Char(string='Ảnh xem trước')
    link_url = fields.Char(string='Link đích / Bài viết')
    body = fields.Text(string='Nội dung / Tiêu đề')
    page_id = fields.Char(string='Mã định danh Trang/MCC')
    page_name = fields.Char(string='Tên Fanpage/Tài khoản')
    
    # Lifetime stats (computed from daily spends)
    clicks = fields.Integer(string='Tổng lượt nhấn', compute='_compute_stats', store=True)
    impressions = fields.Integer(string='Tổng lượt hiển thị', compute='_compute_stats', store=True)
    ads_total_cost = fields.Float(string='Tổng chi phí', compute='_compute_stats', store=True)

    @api.depends('spend_ids.amount', 'spend_ids.clicks', 'spend_ids.impressions')
    def _compute_stats(self):
        for ad in self:
            spends = ad.spend_ids
            ad.ads_total_cost = sum(spends.mapped('amount'))
            ad.clicks = sum(spends.mapped('clicks'))
            ad.impressions = sum(spends.mapped('impressions'))
            
            # Update daily cost to the most recent one for quick reference in list views
            latest = spends.sorted('date', reverse=True)[:1]
            ad.ads_daily_cost = latest.amount if latest else 0.0
            ad.daily_clicks = latest.clicks if latest else 0
            ad.daily_impressions = latest.impressions if latest else 0
    
    oldest_spend_date = fields.Date(string='Thời gian có chi phí lâu nhất')
    last_sync_time = fields.Datetime(string='Lần đồng bộ gần nhất')
    
    # Daily stats (computed from latest history)
    daily_clicks = fields.Integer(string='Nhấn (Hàng ngày)', compute='_compute_stats', store=True)
    daily_impressions = fields.Integer(string='Hiển thị (Hàng ngày)', compute='_compute_stats', store=True)
    ads_daily_cost = fields.Float(string='Chi phí (Hàng ngày)', compute='_compute_stats', store=True)

    currency_id = fields.Many2one(related='campaign_id.ad_account_id.currency_id', store=True, string="Tiền tệ")
    campaign_id = fields.Many2one('utm.campaign', string='Chiến dịch', ondelete='cascade')
    
    # Related fields for filtering
    platform = fields.Selection(related='campaign_id.ads_platform', store=True, string='Nền tảng')
    ad_account_id = fields.Many2one('marketing.ad.account', related='campaign_id.ad_account_id', store=True, string='Tài khoản Ads')
    
    spend_ids = fields.One2many('marketing.ad.post.spend', 'ad_post_id', string='Chi tiết chi phí hàng ngày')
    
    image_display = fields.Html(string='Hình ảnh', compute='_compute_image_display')

    @api.depends('thumbnail_url')
    def _compute_image_display(self):
        for record in self:
            if record.thumbnail_url:
                record.image_display = f'<img src="{record.thumbnail_url}" style="max-height: 50px; border-radius: 4px;"/>'
            else:
                record.image_display = False

class MarketingAdPostSpend(models.Model):
    _name = 'marketing.ad.post.spend'
    _description = 'Chi tiết chi phí hàng ngày theo bài viết'
    _order = 'date desc'

    date = fields.Date(string='Ngày', required=True)
    ad_post_id = fields.Many2one('marketing.ad.post', string='Bài viết', ondelete='cascade')
    clicks = fields.Integer(string='Lượt nhấn')
    impressions = fields.Integer(string='Lượt hiển thị')
    amount = fields.Float(string='Chi phí', digits=(16, 0))
    currency_id = fields.Many2one(related='ad_post_id.currency_id', store=True, string='Tiền tệ')
