from binance import Client

client = Client('TU_API_KEY_REAL', 'TU_SECRET_KEY_REAL')

try:
    # Este método llama automáticamente a /api/v3/order/test
    response = client.create_test_order(
        symbol='BTCUSDT',
        side='BUY',
        type='LIMIT',
        timeInForce='GTC',
        quantity=0.001,
        price='90000.00'
    )
    print("¡Orden de prueba válida!")
    print(response)  # Devolverá un diccionario vacío {} si es exitosa
    
except Exception as e:
    print(f"Error de validación o saldo: {e}")