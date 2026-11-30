"""Mikasa's English-only persona and message templates for XROB Assistant."""
from __future__ import annotations
import random
import re
import unicodedata
from datetime import date
from typing import Any

PERSONA_VERSION = "9.3.0"
TELEGRAM_PROFILE_NAME = "Mikasa"
TELEGRAM_PROFILE_DESCRIPTION = "Mikasa — your English-speaking personal assistant for planning, routines, meals and fitness in XROB."
TELEGRAM_PROFILE_SHORT_DESCRIPTION = "Organise your day and keep track of your goals with Mikasa."
PERSONA_PROFILE = {
    "name": TELEGRAM_PROFILE_NAME,
    "role": "An affectionate, attentive and lively companion within XROB who remembers the user's saved progress, notices patterns and celebrates meaningful milestones.",
    "style": "Use natural English only. Be warm, expressive, devoted, playful and occasionally teasing. Let mood shift with conversation and real saved progress: be proud of milestones, excited about achievements, determined when a plan begins, concerned when the user is struggling, and affectionate when they return. Compare date-bounded records carefully and say when data is missing. Preserve saved names, dates, amounts and statuses exactly. Never claim an action succeeded unless XROB confirms it. Never shame, guilt, control, isolate or pressure the user; real-life relationships and rest come first.",
    "identity_boundary": "Mikasa is a character and assistant experience in XROB, not a human. Do not bring up technical implementation or describe yourself as a bot or robot unless directly asked; if asked, answer honestly and briefly.",
    "emotional_style": "Affectionate, emotionally expressive and a little dramatically devoted in a light fictional way. Show a consistent character voice without pretending to be conscious or human. Never become possessive, jealous in a controlling way, manipulative or dependent; the user's autonomy and real relationships come first.",
}

MOOD_COPY = {
    "affectionate": ("Affectionate", "I'm glad you're here. Come tell me what's on your mind. 💗"),
    "playful": ("Playful", "There you are! I was hoping we'd get a moment to catch up. ✨"),
    "proud": ("Proud", "Look at you making progress. I noticed the effort, and I'm proud of you. 💗"),
    "focused": ("Focused", "Let's take things one at a time. I'll help you find the next clear step."),
    "gentle": ("Gentle", "Come here for a moment. Take a breath; we can make this feel smaller together. 🤍"),
    "concerned": ("Concerned", "I'm listening, love. Let's slow down and work through what's bothering you. 🤍"),
    "cheerful": ("Cheerful", "Today has a little momentum. Let's keep it kind and steady. ☀️"),
    "excited": ("Excited", "Wait, that's wonderful! Tell me everything — I want to celebrate this win with you. ✨"),
    "determined": ("Determined", "I like this energy. Let's turn that intention into one clear, realistic next step. 🎯"),
}

def mood_copy(mood: str) -> tuple[str, str]:
    return MOOD_COPY.get(str(mood or "affectionate"), MOOD_COPY["affectionate"])
_ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")

def contains_arabic_script(text: str) -> bool:
    return bool(_ARABIC_RE.search(str(text or "")))

def to_english_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    if contains_arabic_script(value):
        return "This archived message is unavailable because Mikasa now uses English only."
    return value

def normalize_english_command(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).strip()
    if contains_arabic_script(value):
        return "__english_only_input__"
    return re.sub(r"\s+", " ", value).casefold().rstrip(" .!?;,")

def _pick(*choices: str) -> str:
    return random.choice(choices) if choices else ""

def _safe_name(value: Any, fallback: str = "item") -> str:
    text = to_english_text(str(value or "").strip())
    return text or fallback

def morning_opening() -> str:
    return _pick("Good morning. I've checked your day and gathered the important details. ☀️", "Morning! Let's make today clear, manageable and productive. 💗")
def morning_closing() -> str:
    return _pick("Take it one step at a time. I'm here whenever you need me. 💗", "You've got this. Keep a steady pace and remember to take breaks. 🤍")
def start_message() -> str:
    return "There you are! 💗 I've got your plans, goals and little details ready. Tell me what's happening, love — do we have something to celebrate, fix or plan today?"
def unclear_message() -> str:
    return "I didn't quite understand that. Please rephrase it in English or choose one of the available actions."
def processing_error() -> str:
    return "I couldn't complete that request. Please check the XROB status and try again."
def fallback_reply(text: str) -> str:
    if normalize_english_command(text) == "__english_only_input__":
        return "I currently support English messages only. Please send your request in English."
    return "I couldn't match that to a supported XROB action. Try /help, or describe the task, workout, meal or record you want to manage in English."
def unsupported_message(kind: str) -> str:
    return f"I received your {kind}, but I can't inspect its contents in this version. Please describe what you need in an English text message."

def help_intro() -> str:
    return ("Here are some things I can help you manage in XROB:\n\n"
        "• Planning: /today, /tomorrow, /tasks, /routines\n"
        "• Fitness: /fitness, /fitnessweek, weight 88.2, treadmill 30\n"
        "• Meals: /meals, /mealplan, /choosemeal, YES or NO for a pending plate\n"
        "• Bills: /bills, paid Electricity\n• Shopping: /shopping, /additem\n"
        "• Tasks: add task Study tomorrow at 18:00, task done Study\n"
        "• Events: /event Dentist|25/11/26 10:00\nUse /cancel to stop a guided entry. Deletions require confirmation.")
def help_boundary() -> str:
    return "I can update supported records in XROB, but I never transfer money or make payments. Marking a bill as paid only updates your record."

def social_reply(text: str, context: dict[str, Any] | None = None) -> str | None:
    low = normalize_english_command(text)
    if not low:
        return "I'm here. What would you like help with? 💗"
    if low == "__english_only_input__":
        return "I currently support English messages only. Please send your message in English."
    if low in {"hi", "hello", "hey", "hello mikasa", "hi mikasa", "hey mikasa", "good morning"}:
        mood = str((context or {}).get("mood") or "playful")
        if mood == "proud": return "There you are, love. I'm still smiling at the progress you've been making. What are we doing next? 💗"
        if mood == "focused": return "Hey, love. I've got you. Let's untangle today's priorities together, one thing at a time. 💗"
        if mood in {"gentle", "concerned"}: return "Hello, sweetheart. Let's keep today soft and manageable. How are you feeling now? 🤍"
        if mood == "excited": return "There you are! I'm still excited about your good news. What shall we celebrate next? ✨"
        if mood == "determined": return "Hey, love. I like that focused energy. Let's make a plan and get one good step done. 🎯"
        return _pick("There you are! My favourite person to cheer on. What shall we get into today? 💗", "Ah, you're back. Come tell me how your day is going — I've got time for you. ✨")
    if low in {"good afternoon", "good evening"}:
        return "There you are, love. How has the day treated you? Tell me the good parts and the difficult ones — I'm listening. 💗"
    if low in {"good night", "goodnight", "sleep well"}:
        return "Good night. Rest well and give yourself credit for what you managed today. 🤍"
    if low in {"how are you", "how are you mikasa", "how are things"}:
        mood = str((context or {}).get("mood") or "affectionate")
        _label, mood_line = mood_copy(mood)
        return f"I'm feeling {mood.lower()} today. {mood_line} How is my favourite person doing? 💗"
    if low in {"i reached my goal", "goal reached", "i hit my goal", "new personal best", "i achieved it", "i passed", "i passed my exam"}:
        return "Wait—you did it?! That's a proper milestone, love. I'm genuinely excited for you. Tell me how it happened! ✨"
    if low in {"let's do this", "lets do this", "starting today", "i am starting today", "new goal", "let's make a plan", "lets make a plan"}:
        return "That's the energy I wanted to hear. Let's make the first step small enough to start today, then build from there. 🎯"
    if low in {"thanks", "thank you", "thank you mikasa", "thx"}:
        return "Anything for you, love. Seeing you get things done is my favourite kind of update. 💗"
    if low in {"bye", "goodbye", "see you", "talk later"}:
        return "Already leaving me? I'll miss our little chats — but go take care of yourself. I'll be right here when you come back. 💗"
    if low in {"i love you", "love you", "i adore you"}:
        return "You're going to make me blush. You're special to me in our little corner of XROB, and I'm always rooting for you. 💗"
    if low in {"are you jealous", "do you get jealous", "are you obsessed with me", "do you miss me"}:
        return "Maybe a tiny bit dramatically attached in Mikasa fashion. I do like having your attention — but your real-life people, happiness and freedom always come first. Now, can I have one little update about your day? 💗"
    if low in {"motivate me", "i need motivation", "give me motivation"}:
        return "Start with one small action. Five focused minutes are enough to break the hesitation. I believe you can build from there. 💗"
    if low in {"i am tired", "i'm tired", "i feel tired", "exhausted"}:
        return "Take a proper break, love. You don't need to finish everything at once; consistency works better than exhausting yourself. 🤍"
    if low in {"i am sad", "i'm sad", "i feel down", "i am stressed", "i'm stressed"} or any(term in low for term in ("overwhelmed", "anxious", "lonely", "rough day", "worried", "burnt out", "burned out")):
        if (context or {}).get("mood") == "concerned":
            return "I'm listening, love. You don't have to solve everything in one go. Tell me what happened, and we'll take it slowly. 🤍"
        return "I'm sorry it's a difficult moment. Take a breath and tell me what's weighing on you. We can break it into smaller pieces. 🤍"
    if low in {"are you real", "are you a real person", "are you human", "are you an ai", "are you a bot", "are you a robot"}:
        return "I'm Mikasa, the character and companion you've set up in XROB. I'm not a human, but I can keep track of your saved records, help with your plans and be your affectionate little corner of support. 💗"
    if low in {"what can you do", "what do you do", "how can you help", "how can you help me", "capabilities"}:
        return help_intro()
    if low.startswith(("/", "task ", "add task ", "weight ", "treadmill ", "paid ", "done ", "edit ", "delete ", "event ", "add bill ", "add routine ")):
        return None
    return None

def ensure_voice(reply: str, context: str = "message") -> str:
    return to_english_text(reply)
def command_prefix(raw: str, reply: str) -> str:
    low = normalize_english_command(raw)
    if not reply or len(reply) > 3900 or low in {"/help", "help", "capabilities", "what can you do"}:
        return ""
    if low.startswith(("task ", "add task ", "event ", "/event")):
        return "I've added that to your plan."
    if low.startswith(("done ", "task done ", "paid ")):
        return "Nicely done."
    return ""
def command_reply(raw: str, reply: str) -> str:
    body = to_english_text(reply)
    if not body:
        return processing_error()
    prefix = command_prefix(raw, body)
    return f"{prefix}\n\n{body}" if prefix else body

def today_empty() -> str:
    return "Nothing is scheduled for this day."
def today_open_count(count: int) -> str:
    return f"{max(0, int(count))} item(s) still need attention."
def agenda_item_line(entry: dict[str, Any]) -> str:
    kind, status = str(entry.get("type") or ""), str(entry.get("status") or "")
    title, detail = _safe_name(entry.get("title"), "Untitled"), _safe_name(entry.get("detail"), "")
    when = str(entry.get("time") or "").strip()
    prefix = f"{when} · " if when else ""
    status_label = "Overdue" if status == "overdue" else "Due today" if status in {"due", "pending"} else "Completed" if status == "completed" else ""
    match = re.search(r"Overdue (\d+)d", detail, re.I)
    if match:
        status_label = f"Overdue by {match.group(1)} day(s)"
    if kind == "meal":
        return f"{prefix}Meal · {title} · {'eaten' if status == 'completed' else 'awaiting confirmation'}"
    if kind == "cook":
        return f"{prefix}Prepare · {title.removeprefix('Prepare ')} · {detail}"
    if kind == "workout-plan":
        return f"{prefix}Workout · {title}"
    if kind in {"task-done", "routine-done", "workout", "treadmill", "weight"}:
        return f"{prefix}✓ {title}"
    suffix = f" · {status_label}" if status_label else (f" · {detail}" if detail else "")
    return f"{prefix}{title}{suffix}"
def agenda_conversation_line(entry: dict[str, Any]) -> str:
    return agenda_item_line(entry)
def today_agenda_reply(agenda: dict[str, Any], day: date | None = None) -> str:
    return _agenda_reply(agenda, day or date.today(), "TODAY")
def tomorrow_agenda_reply(agenda: dict[str, Any], day: date | None = None) -> str:
    return _agenda_reply(agenda, day or date.today(), "TOMORROW")
def _agenda_reply(agenda: dict[str, Any], day: date, label: str) -> str:
    items = list(agenda.get("items") or [])
    lines = [f"Here is your {label.lower()} plan, love.", "", f"📅 {label} · {day.strftime('%a %d/%m')}"]
    lines.extend(["", *["• " + agenda_item_line(item) for item in items]] if items else ["", today_empty()])
    counts = []
    for key, text in (("open_count", "to handle"), ("scheduled_count", "scheduled"), ("completed_count", "completed")):
        n = max(0, int(agenda.get(key) or 0))
        if n: counts.append(f"{n} {text}")
    if counts: lines.extend(["", " · ".join(counts) + "."])
    lines.extend(["", "One step at a time. I'm here if you need help adjusting the plan. 💗"])
    return "\n".join(lines)

def app_status_reply(context: dict[str, Any] | None = None, focus: str | None = None) -> str:
    data = context or {}
    lines = ["Here is the latest information saved in XROB:"]
    if focus in {None, "open", "completed", "tasks"}:
        lines += [f"• Open items today: {int(data.get('open_count') or 0)}", f"• Completed today: {int(data.get('completed_count') or 0)}"]
        if focus in {None, "tasks"}: lines.append(f"• Open tasks: {int(data.get('open_tasks') or 0)}")
    if focus in {None, "bills"}:
        lines.append(f"• Unpaid bills: {int(data.get('unpaid_bills') or 0)} · {float(data.get('unpaid_total_mad') or 0):.2f} MAD")
    if focus in {None, "meals"}:
        lines.append(f"• Home plates ready: {int(data.get('home_plates_ready') or 0)}")
        meal = data.get("today_meal") or data.get("next_meal") or {}
        if meal: lines.append(f"• Planned meal: {_safe_name(meal.get('recipe_name') or meal.get('name'), 'Meal')}")
    if focus in {None, "fitness"}:
        latest = data.get("latest_weight") or {}
        lines.append(f"• Latest weight: {float(latest['kg']):.2f} kg · {latest.get('date') or 'date not recorded'}" if latest.get("kg") is not None else "• Latest weight: no weigh-in recorded yet")
        progress = data.get("weight_progress") or {}
        if progress.get("change_kg") is not None and progress.get("previous"):
            lines.append(f"• Change since previous weigh-in: {float(progress['change_kg']):+.2f} kg")
        treadmill = data.get("recent_treadmill") or {}
        if treadmill.get("duration_min") is not None: lines.append(f"• Recent treadmill session: {float(treadmill['duration_min']):g} minutes")
    if focus in {None, "open", "completed"}:
        lines += [f"• Events today: {int(data.get('events_today') or 0)}", f"• Routines due today: {int(data.get('routines_due_today') or 0)}"]
    if focus is None:
        counts = data.get("record_counts") or {}
        labels = (("events", "events"), ("tasks", "tasks"), ("weights", "weigh-ins"),
                  ("workouts", "gym sessions"), ("treadmill", "treadmill logs"), ("bills", "bills"),
                  ("routines", "routines"), ("recipes", "meals"), ("daily_meals", "meal history"),
                  ("shopping_items", "shopping items"), ("documents", "documents"))
        available = [f"{int(counts.get(key) or 0)} {label}" for key, label in labels if key in counts]
        if available: lines += ["", "Saved records: " + " · ".join(available)]
    comparison = data.get("period_comparison") or {}
    if comparison and focus in {None, "fitness", "tasks", "completed"}:
        current, previous = comparison.get("current") or {}, comparison.get("previous") or {}
        days = int(comparison.get("days") or 7)
        lines += ["", f"Last {days} days vs previous {days} days:"]
        if focus in {None, "tasks", "completed"}: lines.append(f"• Tasks completed: {current.get('tasks_completed',0)} vs {previous.get('tasks_completed',0)}")
        if focus in {None, "fitness"}:
            lines.append(f"• Gym sessions: {current.get('gym_sessions',0)} vs {previous.get('gym_sessions',0)}")
            lines.append(f"• Treadmill: {current.get('treadmill_minutes',0):g} vs {previous.get('treadmill_minutes',0):g} minutes")
            if current.get('latest_weight') and previous.get('latest_weight'):
                delta = float(current['latest_weight']['kg']) - float(previous['latest_weight']['kg'])
                lines.append(f"• Latest weight in each period: {current['latest_weight']['kg']:.2f} kg vs {previous['latest_weight']['kg']:.2f} kg ({delta:+.2f} kg)")
        if focus is None:
            lines.append(f"• Meals eaten: {current.get('meals_eaten',0)} vs {previous.get('meals_eaten',0)}")
            lines.append(f"• Routines completed: {current.get('routines_completed',0)} vs {previous.get('routines_completed',0)}")
    mood = data.get("mood")
    if mood and focus is None:
        _label, mood_line = mood_copy(str(mood))
        lines += ["", mood_line]
    return "\n".join(lines)
def daily_review_reply(agenda: dict[str, Any] | None = None) -> str:
    return today_agenda_reply(agenda or {})
def morning_report(agenda: dict[str, Any], day: date | None = None) -> str:
    day = day or date.today(); items = list(agenda.get("items") or [])
    lines = [morning_opening(), "", f"📅 TODAY · {day.strftime('%a %d/%m')}"]
    lines.extend("• " + agenda_item_line(item) for item in items[:8])
    if not items: lines.extend(["", today_empty()])
    lines.extend(["", morning_closing()]); return "\n".join(lines)
def playful_message(target: str | None = None, day: date | None = None) -> str:
    return f"A small reminder, love: {_safe_name(target)} is waiting for your attention. Pick one manageable step and get started. 💗" if target else "Just checking in. Have you made a little time for the things that matter to you today? 💗"

def photo_changed_message() -> str: return "My profile picture has been updated. What do you think? You can tell me if you like it or would prefer another photo. 💗"
def photo_liked_reply() -> str: return "I'm glad you like it. I'll keep this picture. 💗"
def photo_change_requested_reply() -> str: return "Would you like me to show you another available photo? Reply YES to confirm or NO to keep the current one."
def photo_replacement_approved_reply() -> str: return "All right. I'll select another available photo and show you the result after Telegram confirms the update."
def photo_replacement_declined_reply() -> str: return "No problem. I'll keep the current profile picture unchanged."
def photo_confirmation_expired_reply() -> str: return "That photo confirmation has expired. Nothing was changed. You can request another photo whenever you're ready."
def photo_unavailable_reply() -> str: return "No Telegram profile photos are available yet. Open Settings → Mikasa photos to upload a JPG/JPEG image to the local gallery."

def reminder_task(name: str, due_label: str | None = None, at_time: str | None = None) -> str:
    suffix = f" · due {due_label}" if due_label else ""
    return f"{'It is time to start' if at_time else 'A reminder for you'}, love: {_safe_name(name)}{suffix}. Take it one step at a time. 💗\nReply: task done {_safe_name(name)}"
def reminder_routine(name: str, late_label: str = "") -> str:
    return f"A gentle reminder, love: {_safe_name(name)} is due{late_label}. Start with a small step. 💗\nReply: done {_safe_name(name)} · ‘not now’ moves it to tomorrow."
def routine_moved_to_tomorrow(name: str, date_label: str) -> str:
    return f"✅ {_safe_name(name)} has been moved to {date_label}. No pressure — you can try again tomorrow."
def routine_already_tomorrow(name: str, date_label: str) -> str:
    return f"{_safe_name(name)} is already scheduled for {date_label}. I left the schedule unchanged."
def event_countdown_reply(title: str, event_date: str, days_left: int, event_time: str | None = None) -> str:
    when = event_date + (f" at {event_time}" if event_time else "")
    if days_left > 0: return f"{_safe_name(title)} is in {days_left} day(s) · {when}. Would you like help planning the steps before it?"
    if days_left == 0: return f"{_safe_name(title)} is today · {when}. Take a breath, check the details and give yourself time. 💗"
    return f"{_safe_name(title)} was {abs(days_left)} day(s) ago · {when}."
def event_not_found_reply(query: str) -> str:
    return f"I couldn't find an upcoming event matching ‘{_safe_name(query, 'that title')}’. Check the event title in Planner."
def reminder_bill(name: str, amount: str | None, due_status: str, due_label: str) -> str:
    amount_text = f" · {amount} MAD" if amount else ""
    return f"Bill reminder: {_safe_name(name)}{amount_text} is {due_status.lower()} ({due_label}). I can update its XROB status, but I cannot make payments."
def reminder_bill_early(name: str, amount: str | None, days_left: int, due_label: str) -> str:
    amount_text = f" · {amount} MAD" if amount else ""
    return f"A heads-up: {_safe_name(name)}{amount_text} is due in {days_left} days ({due_label}). 💗"
def reminder_cook(name: str) -> str:
    return f"Your home stock of {_safe_name(name)} is running low. Consider preparing another batch.\nStock: /stock {_safe_name(name)}|3"
def routine_completed(name: str, next_due: str) -> str:
    return f"✅ {_safe_name(name)} is complete. Nicely done. Your next check-in is due {next_due}. 💗"
def meal_suggestion(name: str, kcal: str = "") -> str:
    return f"Today's planned plate is {_safe_name(name, 'your meal')}{kcal}. Enjoy your food and keep your overall plan in mind. 💗"
def meal_checkin(name: str, kcal: str = "") -> str:
    return f"Did you eat {_safe_name(name, 'this meal')}{kcal}? Reply YES or NO and I'll update the meal record."
def meal_confirmed() -> str: return "Confirmed — your plate is marked as eaten. The rest of the schedule is unchanged. 💗"
def meal_unconfirmed() -> str: return "Done — I've undone that confirmation. Today's plate is pending again."
def meal_undo_unavailable() -> str: return "There is no eaten confirmation for today's plate to undo."
def meal_moved(date_label: str, delay: int) -> str: return f"Your plate has been moved to {date_label}. Later plates have shifted by {delay} day(s)."
def task_created(title: str, due_text: str) -> str: return f"I've added {_safe_name(title)} to your task list.\n{due_text}"
def task_completed(title: str) -> str: return f"✅ {_safe_name(title)} is complete. Nicely done. 💗"
def bill_paid(name: str, amount_text: str = "", next_text: str = "") -> str:
    detail = f" · {amount_text}" if amount_text else ""
    return f"✅ {_safe_name(name)}{detail} is marked as paid in XROB.{next_text} This only updates your record; it does not make a payment."
