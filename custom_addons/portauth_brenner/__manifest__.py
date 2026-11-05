{
    'name': 'Brenner Portable Authorization',
    'summary': 'Independently authorize supplier sales orders and remittances with PortAuth',
    'version': '19.0.1.2.0',
    'author': 'Capstone Team',
    'license': 'LGPL-3',
    'depends': ['sale_management', 'rpc'],
    'data': ['security/portauth_security.xml', 'security/ir.model.access.csv', 'views/supplier.xml'],
    'application': True,
    'installable': True,
}
