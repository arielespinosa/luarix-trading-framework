# -*- coding: utf-8 -*-
"""`unwrap` -- el desempaquetado de las respuestas de Bitunix.

Bitunix responde 200 tanto si acepta como si rechaza; lo que cambia es
`code` y que `data` viene en null. Estos casos son respuestas reales
capturadas del broker.
"""

import unittest

from app.brokers.bitunix_response import BitunixApiError, unwrap

# Respuesta real ante una IP no autorizada en la whitelist de la API key.
IP_BLOQUEADA = {"code": "100011", "msg": "Trigger IP risk control rules", "data": None, "success": False}
# Respuesta real de /api/spot/v1/user/account con la IP ya autorizada.
BALANCE_OK = {
    "code": 0, "msg": "Success", "success": True,
    "data": [{"coin": "USDT", "balance": "12.5", "balanceLocked": "0"}],
}


class UnwrapTests(unittest.TestCase):
    def test_devuelve_el_payload_cuando_la_llamada_fue_bien(self):
        self.assertEqual(unwrap(BALANCE_OK, "la consulta de balance"), BALANCE_OK["data"])

    def test_rechazo_levanta_con_code_y_msg(self):
        with self.assertRaises(BitunixApiError) as ctx:
            unwrap(IP_BLOQUEADA, "la consulta de balance")
        mensaje = str(ctx.exception)
        self.assertIn("100011", mensaje)
        self.assertIn("Trigger IP risk control rules", mensaje)

    def test_rechazo_levanta_aunque_haya_on_null(self):
        # `on_null` es para "fue bien pero no hay datos", NUNCA para tapar un
        # rechazo -- si no, una API key caducada seria indistinguible de un
        # rango sin velas.
        with self.assertRaises(BitunixApiError):
            unwrap(IP_BLOQUEADA, "la consulta de velas", on_null=[])

    def test_exito_sin_datos_usa_on_null(self):
        vacio = {"code": 0, "msg": "Success", "data": None}
        self.assertEqual(unwrap(vacio, "la consulta de velas", on_null=[]), [])

    def test_exito_sin_datos_y_sin_on_null_levanta(self):
        vacio = {"code": 0, "msg": "Success", "data": None}
        with self.assertRaises(BitunixApiError):
            unwrap(vacio, "la colocacion de la orden")

    def test_code_desconocido_con_datos_pasa(self):
        # No hay documentacion fiable de todos los codigos de exito de
        # Bitunix; tratar uno legitimo como error romperia llamadas que hoy
        # funcionan. El corte se hace donde es inequivoco: sin datos.
        raro = {"code": "00000", "msg": "ok", "data": [{"coin": "BTC"}]}
        self.assertEqual(unwrap(raro, "algo"), [{"coin": "BTC"}])

    def test_respuesta_sin_envoltorio_pasa_tal_cual(self):
        self.assertEqual(unwrap([1, 2, 3], "algo"), [1, 2, 3])
        self.assertEqual(unwrap({"price": "5"}, "algo"), {"price": "5"})

    def test_respuesta_vacia_levanta(self):
        with self.assertRaises(BitunixApiError):
            unwrap(None, "algo")


class AccountDataMappingTests(unittest.TestCase):
    """El mapeo de claves de /api/spot/v1/user/account. Antes leia
    `asset`/`available`, claves que esa respuesta NO tiene, asi que el
    filtro descartaba todo y el balance salia siempre vacio."""

    def _provider(self, raw):
        from app.brokers.account_data.bitunix import BitunixAccountDataProvider

        class FakeClient:
            def get_account_balance(self):
                return raw

        return BitunixAccountDataProvider(FakeClient())

    def test_mapea_coin_y_suma_bloqueado(self):
        raw = {"code": 0, "data": [
            {"coin": "USDT", "balance": "10", "balanceLocked": "2.5"},
            {"coin": "BTC", "balance": "0", "balanceLocked": "0"},
        ]}
        self.assertEqual(self._provider(raw).get_balance(), {"USDT": 12.5, "BTC": 0.0})

    def test_rechazo_del_broker_se_propaga(self):
        with self.assertRaises(BitunixApiError):
            self._provider(IP_BLOQUEADA).get_balance()


if __name__ == "__main__":
    unittest.main()
