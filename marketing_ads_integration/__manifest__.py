{
    'name': 'Marketing Ads Integration',
    'version': '1.0',
    'category': 'Marketing',
    'summary': 'Retrieve Ads costs, manage leads (Coming soon), and report marketer performance',
    'description': """
        - Integration with Google/Facebook Ads to retrieve spend.
        - Track leads generated from campaigns (Coming soon).
        - Performance reporting for marketers.
    """,
    'author': 'Nguyễn Sĩ Huy - Vinaweb',
    'depends': ['utm', 'crm', 'marketing_automation', 'mail'],
    'data': [
        'security/marketing_security.xml',
        'security/ir.model.access.csv',
        'data/marketing_owner_data.xml',
        'views/marketing_spend_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/marketing_sync_wizard_views.xml',
        'views/marketing_ad_account_views.xml',
        'views/utm_campaign_views.xml',
        'views/marketing_ad_post_views.xml',
        'views/cron_jobs.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'marketing_ads_integration/static/src/js/sync_wizard_auto.js',
            'marketing_ads_integration/static/src/js/hide_zero_stats.js',
            'marketing_ads_integration/static/src/scss/marketing_ads.scss',
        ],
    },
    'installable': True,
    'application': True,
    'license': 'OEEL-1',
}
