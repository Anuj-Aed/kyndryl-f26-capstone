"""Make seed records updatable after the prototype's original noupdate release."""


def migrate(cr, version):
    cr.execute(
        """
        UPDATE ir_model_data
           SET noupdate = FALSE
         WHERE module = 'portauth_odoo'
           AND name IN (
               'partner_keyboard_vendor',
               'product_standard_keyboard',
               'product_standard_keyboard_product_template',
               'product_ergonomic_keyboard',
               'product_ergonomic_keyboard_product_template',
               'supplierinfo_standard_keyboard',
               'supplierinfo_ergonomic_keyboard',
               'purchase_order_po_1001',
               'purchase_order_line_standard_keyboard'
           )
        """
    )
