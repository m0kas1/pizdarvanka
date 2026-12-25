from aiogram.fsm.state import State, StatesGroup


class PromoState(StatesGroup):
    waiting_for_code = State()


class AdminBalanceState(StatesGroup):
    waiting_for_identifier = State()
    waiting_for_amount = State()


class AdminDebitState(StatesGroup):
    waiting_for_identifier = State()
    waiting_for_amount = State()


class AdminPromoState(StatesGroup):
    waiting_for_code = State()
    waiting_for_amount = State()
    waiting_for_max_uses = State()


class AdminBroadcastState(StatesGroup):
    waiting_for_text = State()


class AdminResetStatsState(StatesGroup):
    waiting_for_confirmation = State()


class AdminCourseEditState(StatesGroup):
    waiting_for_url = State()
    waiting_for_price = State()
    waiting_for_title = State()
    waiting_for_cheats_url = State()
    waiting_for_bulk_price = State()
    waiting_for_new_title = State()
    waiting_for_new_price = State()
    waiting_for_new_url = State()
