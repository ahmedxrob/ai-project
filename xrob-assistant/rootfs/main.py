name: XROB Assistant
description: Personal life manager with built-in Mikasa, finance tracking, routines, fitness, meals and Home Assistant actions
version: 2.13.0
slug: xrob_assistant
init: false
homeassistant_api: true
startup: services
boot: auto
arch:
  - amd64
ports:
  8090/tcp: 8090
ports_description:
  8090/tcp: XROB Assistant web dashboard and local API
map:
  - addon_config:rw
options:
  telegram_bot_token: ""
  telegram_allowed_chat_id: ""
  timezone: Africa/Casablanca
  login_username: ""
  login_password: ""
  automatic_backups: true
  backup_retention: 14
schema:
  telegram_bot_token: str
  telegram_allowed_chat_id: str
  timezone: str
  login_username: str
  login_password: password
  automatic_backups: bool
  backup_retention: int(3,60)

webui: "http://[HOST]:[PORT:8090]"
panel_icon: mdi:calendar-clock
panel_title: XROB Assistant
