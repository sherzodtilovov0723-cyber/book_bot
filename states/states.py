from aiogram.fsm.state import State, StatesGroup


class NavigationStates(StatesGroup):
    choosing_language = State()
    main_menu = State()
    browsing_category = State()
    searching_catalog = State()
    ai_chat = State()


class AdminStates(StatesGroup):
    menu = State()
    add_direction_title = State()
    add_book_category = State()
    add_book_language = State()
    add_book_title = State()
    add_book_author = State()
    add_book_resource = State()
    add_book_confirm = State()
    edit_book_author = State()
    edit_book_resource = State()
    add_program_title = State()
    add_program_description = State()
    add_program_guide = State()
    add_program_links = State()
    edit_program_field = State()
    add_subject_title = State()
    add_subject_parent = State()
    broadcast = State()
    stats = State()


class CatalogingStates(StatesGroup):
    choosing_direction = State()
    adding_direction = State()
    choosing_subject = State()
    adding_subject = State()
    choosing_program = State()
    adding_program = State()
