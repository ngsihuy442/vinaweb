from odoo import models, fields, api

class MarketingAdAccountOwner(models.Model):
    _name = 'marketing.ad.account.owner'
    _description = 'Chủ sở hữu Tài khoản Ads'
    
    name = fields.Char(string='Tên chủ sở hữu', required=True)
    color = fields.Integer(string='Màu sắc')

class MarketingAdAccount(models.Model):
    _name = 'marketing.ad.account'
    _description = 'Marketing Ad Account'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Account Name', required=True, tracking=True)
    active = fields.Boolean(string='Active', default=True, tracking=True)
    platform = fields.Selection([
        ('facebook', 'Facebook Ads'),
        ('google', 'Google Ads'),
        ('tiktok', 'TikTok Ads'),
    ], string='Platform', required=True, default='facebook', tracking=True)
    owner_id = fields.Many2one('marketing.ad.account.owner', string='Chủ sở hữu', tracking=True)


    campaign_count = fields.Integer(string='Campaigns', compute='_compute_stats')
    utm_campaign_ids = fields.One2many('utm.campaign', 'ad_account_id', string='Chiến dịch')
    total_spend = fields.Float(string='Total Spend', compute='_compute_stats')
    color = fields.Integer(string='Color Index')
    priority = fields.Selection([
        ('0', 'Low'),
        ('1', 'Normal'),
        ('2', 'High'),
        ('3', 'Very High'),
    ], string='Priority', default='0')
    currency_id = fields.Many2one('res.currency', string='Đơn vị tiền tệ', default=lambda self: self.env.company.currency_id, required=True)
    show_api_keys = fields.Boolean(string='Hiển thị mã khóa', default=False)
    is_syncing = fields.Boolean(string='Đang đồng bộ', default=False)
    
    oldest_spend_date = fields.Date(string='Thời gian có chi phí lâu nhất', tracking=True)
    oldest_synced_date = fields.Date(string='Dữ liệu cũ nhất đã đồng bộ', tracking=True)
    latest_synced_date = fields.Date(string='Dữ liệu mới nhất đã đồng bộ', tracking=True)
    last_sync_time = fields.Datetime(string='Lần đồng bộ gần nhất', tracking=True)

    account_external_id = fields.Char(string='Account ID', compute='_compute_account_external_id', store=True)

    @api.model
    def default_get(self, fields_list):
        res = super(MarketingAdAccount, self).default_get(fields_list)
        platform = res.get('platform') or self.env.context.get('default_platform', 'facebook')
        if platform == 'facebook' and not res.get('owner_id'):
            # Fetch default 'Công ty' owner
            company_owner = self.env['marketing.ad.account.owner'].search([('name', '=', 'Công ty')], limit=1)
            if company_owner:
                res['owner_id'] = company_owner.id
        return res

    @api.model_create_multi
    def create(self, vals_list):
        company_owner = None
        for vals in vals_list:
            platform = vals.get('platform') or self.env.context.get('default_platform', 'facebook')
            if platform == 'facebook' and not vals.get('owner_id'):
                if not company_owner:
                    company_owner = self.env['marketing.ad.account.owner'].search([('name', '=', 'Công ty')], limit=1)
                    if not company_owner:
                        company_owner = self.env['marketing.ad.account.owner'].create({'name': 'Công ty'})
                vals['owner_id'] = company_owner.id
        return super().create(vals_list)

    @api.depends('platform', 'fb_ad_account_id', 'gg_customer_id')
    def _compute_account_external_id(self):
        for acc in self:
            if acc.platform == 'facebook':
                acc.account_external_id = acc.fb_ad_account_id
            elif acc.platform == 'google':
                acc.account_external_id = acc.gg_customer_id
            else:
                acc.account_external_id = False

    def action_toggle_api_keys(self):
        for record in self:
            record.show_api_keys = not record.show_api_keys

    def action_fetch_platform_currency(self):
        self.ensure_one()
        if self.platform == 'facebook':
            if not self.fb_access_token or not self.fb_ad_account_id:
                return
            import requests
            url = f"https://graph.facebook.com/v19.0/{self.fb_ad_account_id}"
            params = {
                'access_token': self.fb_access_token,
                'fields': 'currency'
            }
            resp = requests.get(url, params=params)
            if resp.ok:
                data = resp.json()
                currency_code = data.get('currency')
                if currency_code:
                    currency = self.env['res.currency'].search([('name', '=', currency_code)], limit=1)
                    if currency:
                        self.currency_id = currency.id
                        return True
        return False

    def _compute_stats(self):
        for acc in self:
            account_ids = [acc.id] + acc.child_ids.ids
            campaigns = self.env['utm.campaign'].search([('ad_account_id', 'in', account_ids)])
            acc.campaign_count = len(campaigns)
            acc.total_spend = sum(campaigns.mapped('total_spend'))

    sub_account_count = fields.Integer(string='Tài khoản con', compute='_compute_sub_account_count')

    def _compute_sub_account_count(self):
        for acc in self:
            acc.sub_account_count = len(acc.child_ids)

    def action_view_sub_accounts(self):
        self.ensure_one()
        return {
            'name': f'Tài khoản con của {self.name}',
            'type': 'ir.actions.act_window',
            'res_model': 'marketing.ad.account',
            'view_mode': 'list,form',
            'domain': [('parent_id', '=', self.id)],
            'context': {
                'default_parent_id': self.id,
                'default_platform': self.platform
            },
        }

    def action_view_campaigns(self):
        self.ensure_one()
        # Find the custom kanban view ID from the XML
        kanban_view = self.env.ref('marketing_ads_integration.utm_campaign_view_kanban_ads', raise_if_not_found=False)
        account_ids = [self.id] + self.child_ids.ids
        return {
            'name': self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'utm.campaign',
            'view_mode': 'kanban,list,form',
            'domain': [('ad_account_id', 'in', account_ids)],
            'views': [(kanban_view.id if kanban_view else False, 'kanban'), (False, 'list'), (False, 'form')],
            'context': {
                'default_ad_account_id': self.id,
                'group_by': 'ads_stage_id',
                'search_default_group_by_ads_stage': 1,
                'default_ads_platform': self.platform
            },
        }

    # Facebook fields
    fb_access_token = fields.Char(string='Facebook Access Token')
    fb_ad_account_id = fields.Char(string='Facebook Ad Account ID')
    fb_app_id = fields.Char(string='Facebook App ID')
    fb_app_secret = fields.Char(string='Facebook App Secret')
    fb_token_expiration = fields.Datetime(string='Token Expiration Date')

    def action_exchange_fb_token(self):
        import requests
        from datetime import datetime, timedelta
        from odoo.exceptions import UserError
        
        for acc in self:
            if not acc.fb_access_token or not acc.fb_app_id or not acc.fb_app_secret:
                raise UserError("Vui lòng nhập đầy đủ Access Token (ngắn hạn), App ID và App Secret.")
                
            url = "https://graph.facebook.com/v19.0/oauth/access_token"
            params = {
                'grant_type': 'fb_exchange_token',
                'client_id': acc.fb_app_id,
                'client_secret': acc.fb_app_secret,
                'fb_exchange_token': acc.fb_access_token,
            }
            try:
                resp = requests.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    new_token = data.get('access_token')
                    expires_in = data.get('expires_in', 60*60*24*60) # Default to 60 days
                    acc.fb_access_token = new_token
                    acc.fb_token_expiration = datetime.now() + timedelta(seconds=expires_in)
                    acc.message_post(body=f"✅ Đã đổi mã Token dài hạn thành công! Hết hạn sau {int(expires_in/86400)} ngày.")
                else:
                    raise UserError(f"Trao đổi Token thất bại:\n{resp.text}")
            except Exception as e:
                raise UserError(f"Lỗi hệ thống khi gọi Facebook API: {e}")

    def action_check_fb_token(self):
        import requests
        from datetime import datetime
        from odoo.exceptions import UserError
        
        self.ensure_one()
        if not self.fb_access_token:
            raise UserError("Vui lòng nhập Access Token để kiểm tra.")
            
        url = "https://graph.facebook.com/debug_token"
        params = {
            'input_token': self.fb_access_token,
            'access_token': self.fb_access_token,
        }
        resp = requests.get(url, params=params)
        if resp.status_code == 200:
            data = resp.json().get('data', {})
            is_valid = data.get('is_valid')
            expires_at = data.get('expires_at', 0)
            
            if not is_valid:
                error_msg = data.get('error', {}).get('message', 'Không rõ nguyên nhân')
                raise UserError(f"Token không hợp lệ hoặc đã bị thu hồi!\nLý do: {error_msg}")
                
            if expires_at == 0:
                self.fb_token_expiration = False
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Thời hạn Token',
                        'message': 'Token đang hoạt động và là loại vĩnh viễn (không bao giờ hết hạn).',
                        'type': 'success',
                        'sticky': False,
                    }
                }
            else:
                exp_date = datetime.fromtimestamp(expires_at)
                self.fb_token_expiration = exp_date
                days_left = (exp_date - datetime.now()).days
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Trạng thái Token hợp lệ',
                        'message': f'Hết hạn lúc: {exp_date.strftime("%H:%M %d/%m/%Y")}\nCòn lại: {days_left} ngày.',
                        'type': 'info',
                        'sticky': False,
                    }
                }
        else:
            raise UserError(f"Không thể kiểm tra Token:\n{resp.text}")

    def action_fetch_fb_account_name(self):
        self.ensure_one()
        if self.platform == 'facebook':
            if not self.fb_access_token or not self.fb_ad_account_id:
                return
            import requests
            from odoo.exceptions import UserError
            account_id = self.fb_ad_account_id.strip()
            if not account_id.startswith('act_'):
                account_id = f"act_{account_id}"
            url = f"https://graph.facebook.com/v19.0/{account_id}"
            params = {
                'access_token': self.fb_access_token,
                'fields': 'name'
            }
            try:
                resp = requests.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    name = data.get('name')
                    if name:
                        self.name = name
                        return {
                            'type': 'ir.actions.client',
                            'tag': 'display_notification',
                            'params': {
                                'title': 'Đồng bộ Thành công',
                                'message': f'Đã cập nhật tên tài khoản quảng cáo thành: {name}',
                                'type': 'success',
                                'sticky': False,
                            }
                        }
                    else:
                        raise UserError("Facebook API phản hồi thành công nhưng không có dữ liệu 'name'.")
                else:
                    raise UserError(f"Không thể lấy thông tin tài khoản:\n{resp.text}")
            except Exception as e:
                if isinstance(e, UserError):
                    raise
                raise UserError(f"Lỗi hệ thống khi gọi Facebook API: {e}")

    # Google fields
    gg_developer_token = fields.Char(string='Google Developer Token')
    gg_client_id = fields.Char(string='Google Client ID')
    gg_client_secret = fields.Char(string='Google Client Secret')
    gg_refresh_token = fields.Char(string='Google Refresh Token')
    gg_access_token = fields.Char(string='Google Access Token', readonly=True, tracking=True)
    gg_token_expiration = fields.Datetime(string='Hạn Access Token', readonly=True, tracking=True)
    gg_customer_id = fields.Char(string='Google Account ID (MCC/Sub)')
    gg_status = fields.Selection([
        ('ENABLED', 'Đang hoạt động'),
        ('PAUSED', 'Tạm dừng'),
        ('SUSPENDED', 'Bị đình chỉ'),
        ('CLOSED', 'Đã đóng'),
        ('CANCELED', 'Đã hủy'),
        ('REMOVED', 'Đã xóa'),
        ('UNKNOWN', 'Không rõ')
    ], string='Trạng thái GG Ads', default='UNKNOWN', store=True)
    
    # Hierarchy for Google Ads MCC -> Sub Accounts
    parent_id = fields.Many2one('marketing.ad.account', string='Parent Account (MCC)', ondelete='cascade', index=True)
    child_ids = fields.One2many('marketing.ad.account', 'parent_id', string='Sub Accounts')
    is_mcc = fields.Boolean(string='Là tài khoản MCC', compute='_compute_is_mcc', store=True)

    @api.depends('parent_id')
    def _compute_is_mcc(self):
        for acc in self:
            acc.is_mcc = not bool(acc.parent_id) and acc.platform == 'google'

    def _get_google_credentials(self):
        self.ensure_one()
        source = self.parent_id if self.parent_id else self
        return {
            'client_id': source.gg_client_id,
            'client_secret': source.gg_client_secret,
            'refresh_token': source.gg_refresh_token,
            'developer_token': source.gg_developer_token,
        }

    def action_refresh_gg_token(self):
        token = self._get_google_access_token(force_refresh=True)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Thành công',
                'message': 'Đã lấy Google Access Token mới thành công!',
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _get_google_access_token(self, force_refresh=False):
        """ Xin và lưu đệm Access Token, tự động Refresh nếu hết hạn """
        import requests
        from odoo.exceptions import UserError
        from datetime import datetime, timedelta
        
        self.ensure_one()
        source = self.parent_id if self.parent_id else self

        # Trả về token cũ nếu chưa hết hạn
        if not force_refresh and source.gg_access_token and source.gg_token_expiration:
            if source.gg_token_expiration > datetime.now() + timedelta(minutes=5):
                return source.gg_access_token

        creds = source._get_google_credentials()
        url = "https://oauth2.googleapis.com/token"
        data = {
            'client_id': (creds['client_id'] or '').strip(),
            'client_secret': (creds['client_secret'] or '').strip(),
            'refresh_token': (creds['refresh_token'] or '').strip(),
            'grant_type': 'refresh_token',
        }
        try:
            resp = requests.post(url, data=data, timeout=15)
            if resp.status_code == 200:
                payload = resp.json()
                new_token = payload.get('access_token')
                expires_in = payload.get('expires_in', 3600)
                
                source.write({
                    'gg_access_token': new_token,
                    'gg_token_expiration': datetime.now() + timedelta(seconds=expires_in)
                })
                return new_token
            else:
                raise UserError(f"Lỗi lấy Access Token từ Google: {resp.text}\nVui lòng kiểm tra lại Refresh Token/Client ID.")
        except requests.exceptions.Timeout:
            raise UserError("Yêu cầu gửi lên Google bị quá hạn (Timeout). Vui lòng thử lại!")
        except Exception as e:
            if isinstance(e, UserError):
                raise
            raise UserError(f"Lỗi hệ thống khi gọi Google Auth: {e}")

    def action_fetch_gg_account_name(self):
        """ Fetch Manager Account (MCC) Name and update record name using GAQL search """
        import requests
        from odoo.exceptions import UserError
        self.ensure_one()
        
        access_token = self._get_google_access_token()
        creds = self._get_google_credentials()
        mcc_id = self.parent_id.gg_customer_id.replace('-', '').strip() if self.parent_id else self.gg_customer_id.replace('-', '').strip()
        customer_id = self.gg_customer_id.replace('-', '').strip()
        
        # Sử dụng GAQL để lấy thông tin an toàn nhất qua POST search
        url = f"https://googleads.googleapis.com/v20/customers/{customer_id}/googleAds:search"
        headers = {
            'Authorization': f'Bearer {access_token}',
            'developer-token': creds['developer_token'],
            'login-customer-id': mcc_id
        }
        query = f"SELECT customer.id, customer.descriptive_name FROM customer"
        
        try:
            resp = requests.post(url, headers=headers, json={"query": query})
            if resp.status_code == 200:
                results = resp.json().get('results', [])
                if results and 'customer' in results[0]:
                    name = results[0]['customer'].get('descriptiveName', '')
                    if name:
                        self.name = name
                        return {
                            'type': 'ir.actions.client',
                            'tag': 'display_notification',
                            'params': {
                                'title': 'Cập nhật Thành công',
                                'message': f'Đã cập nhật tên tài khoản thành: {name}',
                                'type': 'success',
                            }
                        }
                    else:
                        raise UserError("API trả về thành công nhưng không có tên hiển thị (descriptive_name).")
                else:
                    raise UserError("Không tìm thấy thông tin Customer trong phản hồi API.")
            else:
                raise UserError(f"Lỗi lấy thông tin Google Ads: {resp.text}")
        except Exception as e:
            if isinstance(e, UserError):
                raise
            raise UserError(f"Lỗi truy vấn API Google Ads: {e}")

    def action_sync_sub_accounts(self):
        """ Trạm: Đồng bộ danh sách tài khoản con (CustomerClients) """
        import requests
        from odoo.exceptions import UserError
        self.ensure_one()
        if not self.is_mcc:
            raise UserError("Chỉ có thể đồng bộ tài khoản con từ MCC (Tài khoản cha).")
            
        access_token = self._get_google_access_token()
        creds = self._get_google_credentials()
        mcc_id = self.gg_customer_id.replace('-', '').strip()
        
        query = """
            SELECT customer_client.id, customer_client.descriptive_name, customer_client.status
            FROM customer_client
            WHERE customer_client.manager = FALSE
        """
        url = f"https://googleads.googleapis.com/v20/customers/{mcc_id}/googleAds:search"
        headers = {
            'Authorization': f'Bearer {access_token}',
            'developer-token': creds['developer_token'],
            'login-customer-id': mcc_id
        }
        
        try:
            resp = requests.post(url, headers=headers, json={"query": query})
            if resp.status_code == 200:
                results = resp.json().get('results', [])
                created_count = 0
                for row in results:
                    client_data = row.get('customerClient', {})
                    if not client_data: continue
                    client_id = str(client_data.get('id', ''))
                    if not client_id: continue
                    
                    existing = self.env['marketing.ad.account'].with_context(active_test=False).search([
                        ('gg_customer_id', '=', client_id),
                        ('platform', '=', 'google')
                    ], limit=1)
                    
                    name = client_data.get('descriptiveName') or f"GG-{client_id}"
                    status = client_data.get('status', 'ENABLED')
                    active = status in ['ENABLED', 'PAUSED']
                    
                    if not existing:
                        self.env['marketing.ad.account'].create({
                            'name': name,
                            'platform': 'google',
                            'gg_customer_id': client_id,
                            'parent_id': self.id,
                            'active': active,
                            'gg_status': status,
                        })
                        created_count += 1
                    else:
                        existing.write({
                            'name': name,
                            'parent_id': self.id,
                            'active': active,
                            'gg_status': status,
                        })
                        
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Đồng bộ Thành công',
                        'message': f'Đã cập nhật/tạo mới {created_count} tài khoản con mới.',
                        'type': 'success',
                    }
                }
            else:
                raise UserError(f"Lỗi truy vấn danh sách tài khoản con: {resp.text}")
        except Exception as e:
            raise UserError(f"Lỗi kết nối: {e}")

    def action_fetch_gg_clients(self):
        """ Trạm 2: Quét danh sách khách hàng (Discovery) - Show summary of statuses """
        import requests
        from odoo.exceptions import UserError
        from collections import Counter
        self.ensure_one()
        
        access_token = self._get_google_access_token()
        mcc_id = self.gg_customer_id.replace('-', '').strip()
        
        url = f"https://googleads.googleapis.com/v20/customers/{mcc_id}/googleAds:search"
        headers = {
            'Authorization': f'Bearer {access_token}',
            'developer-token': self.gg_developer_token,
            'login-customer-id': mcc_id
        }
        # Query to find all sub-clients with status (removing level restriction to see deep hierarchy)
        query = "SELECT customer_client.id, customer_client.descriptive_name, customer_client.status FROM customer_client WHERE customer_client.manager = False"
        
        try:
            resp = requests.post(url, headers=headers, json={'query': query})
            if resp.status_code == 200:
                results = resp.json().get('results', [])
                total_count = len(results)
                
                # Aggregate statuses
                status_counts = Counter()
                for res in results:
                    status = res['customerClient'].get('status', 'UNKNOWN')
                    status_counts[status] += 1
                
                # Format friendly status names for the notification
                status_labels = {
                    'ENABLED': 'Đang hoạt động (Enabled)',
                    'PAUSED': 'Tạm dừng (Paused)',
                    'SUSPENDED': 'Bị đình chỉ (Suspended)',
                    'CLOSED': 'Đã đóng (Closed)',
                    'REMOVED': 'Đã xóa (Removed)',
                    'UNKNOWN': 'Không rõ'
                }
                
                summary_lines = [f"📊 Tổng số tài khoản con: {total_count}"]
                for status, count in status_counts.items():
                    label = status_labels.get(status, status)
                    icon = "✅" if status == 'ENABLED' else ("🟡" if status == 'PAUSED' else "❌")
                    summary_lines.append(f"{icon} {label}: {count}")

                message = "\n".join(summary_lines) if results else "Không tìm thấy tài khoản con nào."
                
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Google Ads Account Summary',
                        'message': message,
                        'type': 'info',
                        'sticky': True,
                    }
                }
            else:
                raise UserError(f"Lỗi lấy danh sách tài khoản con: {resp.text}")
        except Exception as e:
            raise UserError(f"Lỗi API Google Ads: {e}")

    def action_sync_today(self):
        for record in self:
            today = fields.Date.today().strftime('%Y-%m-%d')
            if record.platform == 'facebook':
                self.env['marketing.spend']._sync_facebook_ads_account(record, today)
            elif record.platform == 'google':
                self.env['marketing.spend']._sync_google_ads_account(record, today, today)

    def action_sync_yesterday(self):
        import datetime
        for record in self:
            yesterday = (fields.Date.today() - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
            if record.platform == 'facebook':
                self.env['marketing.spend']._sync_facebook_ads_account(record, yesterday)
            elif record.platform == 'google':
                self.env['marketing.spend']._sync_google_ads_account(record, yesterday, yesterday)
