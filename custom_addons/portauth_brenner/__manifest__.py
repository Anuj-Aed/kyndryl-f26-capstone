{
    'name': 'Brenner Portable Authorization',
    'summary': 'Independently authorize supplier sales orders and remittances with PortAuth',
    'version': '19.0.1.0.0',
    'author': 'Capstone Team',
    'license': 'LGPL-3',
    'depends': ['sale_management', 'rpc'],
    'data': ['security/ir.model.access.csv', 'views/supplier.xml'],
    'application': True,
    'installable': True,
}
