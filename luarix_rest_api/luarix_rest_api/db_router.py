class BacktestingRouter:
    """Enruta la app `marketdata` (caché de velas OHLCV) a la BD `backtesting`
    (TimescaleDB, credenciales LUARIX_BACKTESTING_SERVER_* en .env) — el resto
    del proyecto sigue en `default` (LUARIX_BACKEND_SERVER_*)."""

    route_app_labels = {"marketdata"}

    def db_for_read(self, model, **hints):
        return "backtesting" if model._meta.app_label in self.route_app_labels else None

    def db_for_write(self, model, **hints):
        return "backtesting" if model._meta.app_label in self.route_app_labels else None

    def allow_relation(self, obj1, obj2, **hints):
        labels = self.route_app_labels
        if obj1._meta.app_label in labels or obj2._meta.app_label in labels:
            return obj1._meta.app_label == obj2._meta.app_label
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if app_label in self.route_app_labels:
            return db == "backtesting"
        return db == "default"
