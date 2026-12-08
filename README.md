# Meli Margin Guard & BuyBox Floor (MERCADOLIVRE)

Automates real-time net margin calculation per SKU by factoring in the R$ 6.00 fixed fee for items under R$ 79, variable commissions (11-19%), and dynamic Mercado Envios freight. It prevents automated repricers from dropping BuyBox prices below your specific tax-adjusted profitability floor.

- **Live Cloud Console & OAuth Install:** https://www.cronorio.com.br/platform-hub/apps/mercadolivre/meli-margin-guard-buybox-floor
- **REST Execution Endpoint:** `https://www.cronorio.com.br/platform-hub/api/mercadolivre/meli-margin-guard-buybox-floor/execute`
- **Webhook Receiver:** `https://www.cronorio.com.br/platform-hub/webhooks/mercadolivre/meli-margin-guard-buybox-floor`
- **Commercial License (Stripe / PIX):** https://www.cronorio.com.br/venture-studio/apps/meli-margin-guard-buybox-floor/checkout.php?plan=Pro&amount=79

## Run Tests Locally
```bash
pytest test_handler.py -v
```
