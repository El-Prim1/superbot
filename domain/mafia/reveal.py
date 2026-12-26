import html

from domain.mafia.models import ForwardOrigin, ForwardedSender, RevealText


ROLE_NAMES = {
    "sherif": "🕵️‍♂️ Комиссар",
    "mistress": "💃🏼 Любовница",
    "homeless": "🍺 Бомж",
    "doctor": "👨🏼‍⚕️ Доктор",
}

REVEAL_TEMPLATES: dict[str, str | tuple[str, ...]] = {
    "sherif": (
        "{target} - 🤵🏼 Мафия",
        "Кого будем проверять? \n\nТы ушёл проверять {target}\n\n{target} - 🤵🏼 Мафия",
        "Кого будем проверять? \n\nТы ушёл проверять {target}\n\n{target} - 🤵🏻 Дон",
    ),
    "mistress": "С кем будем спать? \n\nТы выбрал {target}",
    "homeless": "Ночью ты пришёл за бутылкой к {target1} и увидел там {target2}",
    "doctor": "Кого будем лечить? \n\nТы выбрал {target}",
}


def resolve_forward_sender(
    origin: ForwardOrigin | None,
) -> ForwardedSender | None:
    if origin is None:
        return None

    if origin.kind == "user":
        if origin.sender_is_bot:
            return ForwardedSender(name=None, is_bot=True)
        return ForwardedSender(name=origin.sender_first_name)
    if origin.kind == "hidden_user":
        return ForwardedSender(name=origin.hidden_sender_name)
    if origin.kind == "channel":
        return ForwardedSender(name=origin.chat_title)
    if origin.kind == "chat":
        return ForwardedSender(name=origin.author_signature or "Аноним")
    return ForwardedSender(name=None)


def build_reveal_texts(template: str, **kwargs: str) -> RevealText:
    raw_text = template.format(**kwargs)
    safe_kwargs = {key: html.escape(value) for key, value in kwargs.items()}
    formatted_template = template.format(**safe_kwargs)
    return RevealText(
        raw=raw_text,
        html=f"<code>{formatted_template}</code>",
    )


def build_reveal_templates(
    role_key: str,
    target: str,
    *,
    first_target: str | None = None,
) -> tuple[RevealText, ...]:
    template = REVEAL_TEMPLATES[role_key]
    if role_key == "sherif":
        if isinstance(template, str):
            raise TypeError("Expected multiple sheriff templates")
        return tuple(build_reveal_texts(item, target=target) for item in template)
    if role_key == "homeless":
        if not first_target:
            return ()
        if not isinstance(template, str):
            raise TypeError("Expected a single homeless template")
        return (
            build_reveal_texts(
                template,
                target1=first_target,
                target2=target,
            ),
        )
    if not isinstance(template, str):
        raise TypeError(f"Expected a single Reveal template for {role_key!r}")
    return (build_reveal_texts(template, target=target),)
