"""05 Work entry only. Importing this file does not start a trial or read data."""
HOUSEHOLD = "Arthur"


def mount(work, *, load_runtime, private_directory, thread, latest_receipt, read_login):
    """Only the verified host supplies these arguments. Never call from HTML."""
    if HOUSEHOLD != "Arthur" or work.household != HOUSEHOLD or work.number != 5:
        raise PermissionError("MENU05_PILOT_NOT_AUTHORIZED")
    return work.enable_menu05_messages(
        load_runtime=load_runtime, private_directory=private_directory, thread=thread,
        latest_receipt=latest_receipt, read_login=read_login)
