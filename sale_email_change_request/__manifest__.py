{
    'name': 'Sale Email Change Request',
    'version': '18.0.1.0.0',
    'category': 'Sales',
    'depends': ['sale_stock'],
    'data': [
        'security/ir.model.access.csv',
        'security/security.xml',
        'views/sale_order_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
