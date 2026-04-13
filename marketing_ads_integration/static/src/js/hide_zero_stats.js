/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { onMounted, onPatched } from "@odoo/owl";

patch(FormController.prototype, {
    setup() {
        super.setup();
        const hideZeroStatButtons = () => {
            if (this.props.resModel === 'utm.campaign') {
                // Find all stat buttons
                const buttons = document.querySelectorAll('.oe_stat_button');
                buttons.forEach(btn => {
                    const textSpan = btn.querySelector('.o_stat_text');
                    const valSpan = btn.querySelector('.o_stat_value');
                    
                    if (valSpan && textSpan) {
                        const val = valSpan.innerText.trim();
                        const text = textSpan.innerText.trim().toLowerCase();
                        
                        // Check if value is logically zero
                        const isZero = val === '0' || val === '0.00' || val === '0,00' || val === '0 đ' || val === '0đ' || val === '0,00 đ' || val === '0.00 đ';
                        
                        if (isZero) {
                            if (text.includes('doanh thu') || text.includes('báo giá') || 
                                text.includes('lead') || text.includes('nhấn')) {
                                btn.classList.add('d-none');
                            }
                        } else {
                            if (text.includes('doanh thu') || text.includes('báo giá') || 
                                text.includes('lead') || text.includes('nhấn')) {
                                btn.classList.remove('d-none');
                            }
                        }
                    }
                });
            }
        };
        
        onMounted(() => {
            setTimeout(hideZeroStatButtons, 100);
        });
        onPatched(() => {
            setTimeout(hideZeroStatButtons, 100);
        });
    }
});
