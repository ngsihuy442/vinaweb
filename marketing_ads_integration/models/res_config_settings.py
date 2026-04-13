from odoo import models, fields

class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # Facebook Ads
    fb_access_token = fields.Char(string='Facebook Access Token', config_parameter='marketing_ads.fb_access_token')
    fb_ad_account_id = fields.Char(string='Facebook Ad Account ID', config_parameter='marketing_ads.fb_ad_account_id')

    # Google Ads
    gg_developer_token = fields.Char(string='Google Developer Token', config_parameter='marketing_ads.gg_developer_token')
    gg_client_id = fields.Char(string='Google Client ID', config_parameter='marketing_ads.gg_client_id')
    gg_client_secret = fields.Char(string='Google Client Secret', config_parameter='marketing_ads.gg_client_secret')
    gg_refresh_token = fields.Char(string='Google Refresh Token', config_parameter='marketing_ads.gg_refresh_token')
    gg_customer_id = fields.Char(string='Google Customer ID', config_parameter='marketing_ads.gg_customer_id')
