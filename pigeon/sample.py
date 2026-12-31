"""A made-up inbox for the public demo. Every name, project and number here is invented."""
import time

from . import store

ME = {"name": "Sam Okafor", "username": "samokafor"}
H = 3600

# (source, chat_id, title, kind, muted, archived, members, [(hours_ago, sender, text, flags)])
# flags: o = sent by you, m = mentions you
CHATS = [
    ("telegram", "t1", "Ines Marchetti", "dm", 0, 0, 2, [
        (30, "Ines Marchetti", "Hey Sam, the judges liked the demo a lot", ""),
        (29, "ME", "That's great to hear, thanks Ines", "o"),
        (5, "Ines Marchetti", "Can you send the wallet address for the prize before Friday 18:00 UTC? Finance closes the batch then.", ""),
    ]),
    ("telegram", "t2", "Tunde (Lantern Labs)", "dm", 0, 0, 2, [
        (52, "Tunde (Lantern Labs)", "Are you still up for pairing on the indexer this week?", ""),
        (51, "Tunde (Lantern Labs)", "Voice note (0:19): No rush on the indexer, just tell me which day works. Thursday or Friday afternoon is best on my side.", ""),
    ]),
    ("telegram", "t16", "Bisi Adeyemi", "dm", 0, 0, 2, [
        (20, "Bisi Adeyemi", "Thanks for the call earlier, very useful", ""),
        (4, "Bisi Adeyemi", "Hi Sam, can you send me the Lantern grant budget spreadsheet before our call on Thursday? "
            "I want to check the numbers first.", ""),
    ]),
    ("telegram", "t3", "Mum", "dm", 0, 0, 2, [
        (9, "Mum", "Call me when you are free, nothing urgent", ""),
        (8, "ME", "Will call tonight", "o"),
    ]),
    ("telegram", "t4", "Harbor Hack Builders", "group", 0, 0, 1840, [
        (26, "Priya N", "anyone else getting rate limited on the faucet?", ""),
        (25, "Dmitri", "yes same since morning", ""),
        (20, "Kofi A", "gm builders", ""),
        (11, "Lena (Harbor team)", "@samokafor your submission is missing the demo video link, can you add it in the form? "
             "We can't score it without one.", "m"),
        (10, "Priya N", "faucet is back", ""),
        (3, "Dmitri", "what time is the closing call?", ""),
        (2, "Kofi A", "I think 4pm", ""),
    ]),
    ("telegram", "t5", "Harbor Hack Announcements", "channel", 0, 0, 5210, [
        (70, "Harbor Hack Announcements", "Week 2 office hours are on Wednesday. Bring your questions.", ""),
        (16, "Harbor Hack Announcements", "Reminder: submissions close on Sunday 3 January at 23:59 UTC. "
             "No extensions this time. The form link is pinned.", ""),
    ]),
    ("telegram", "t6", "Quill Protocol Community", "group", 0, 0, 22400, [
        (40, "moonfarmer", "when token", ""), (39, "zed", "soon", ""), (33, "Aria", "price talk goes in the other chat please", ""),
        (28, "moonfarmer", "ok but when", ""), (21, "bolt77", "gm", ""), (19, "zed", "gm", ""), (14, "kay", "anyone tried the new bridge", ""),
        (7, "bolt77", "works fine for me", ""), (4, "moonfarmer", "wen", ""), (1, "zed", "lol", ""),
    ]),
    ("telegram", "t7", "Quill Protocol News", "channel", 0, 0, 48100, [
        (44, "Quill Protocol News", "Our new brand is live. Tell us what you think!", ""),
        (22, "Quill Protocol News", "Testnet season winners are out. Congratulations to the top 20, listed below. "
             "#7 samokafor. Winners must claim through the portal within 7 days or the reward returns to the pool.", ""),
    ]),
    ("telegram", "t8", "Lagos Devs", "group", 0, 0, 3120, [
        (60, "Chidi", "who is going to the meetup on the 9th?", ""), (59, "Amaka", "me", ""), (36, "Bayo", "venue changed btw", ""),
        (18, "Chidi", "new venue is the hub on Admiralty Way", ""),
    ]),
    ("telegram", "t9", "Flatmates", "group", 0, 0, 4, [
        (27, "Jo", "rent is due on the 1st, I'll collect on the 30th", ""),
        (26, "ME", "ok", "o"),
        (6, "Jo", "Sam can you send your share by tomorrow evening? Landlord wants it early because of the holiday.", "m"),
    ]),
    ("telegram", "t10", "Alpha Leaks Daily", "channel", 0, 0, 91000, [
        (50, "Alpha Leaks Daily", "5 airdrops you are sleeping on", ""), (38, "Alpha Leaks Daily", "This coin will 40x, thread", ""),
        (24, "Alpha Leaks Daily", "Last chance to claim your free spin, link in bio", ""), (12, "Alpha Leaks Daily", "New giveaway, 3 winners", ""),
        (2, "Alpha Leaks Daily", "Deadline today to join our VIP", ""),
    ]),
    ("telegram", "t11", "Old Bootcamp Cohort 2023", "group", 0, 0, 212, [
        (900, "Rahul", "happy new year everyone", ""), (880, "Tess", "hny!", ""), (300, "Rahul", "anyone hiring?", ""),
    ]),
    ("telegram", "t12", "NFT Mint Alerts", "channel", 0, 0, 15400, [
        (48, "NFT Mint Alerts", "Mint live now", ""), (30, "NFT Mint Alerts", "Mint live now", ""), (10, "NFT Mint Alerts", "Mint live now", ""),
    ]),
    ("telegram", "t13", "Design Crit Circle", "group", 0, 0, 38, [
        (31, "Noor", "posting my landing page for crit in a bit", ""),
        (13, "Noor", "Sam, you said you'd review the pricing section, any chance today? I ship tomorrow morning.", "m"),
    ]),
    ("discord", "d1", "Harbor Hack #announcements", "announcement", 0, 0, 0, [
        (16, "Harbor Hack #announcements", "Submissions close Sunday 3 January 23:59 UTC. A demo video is required. "
             "Projects without one will not be scored.", ""),
        (4, "Harbor Hack #announcements", "Closing call is today at 16:00 UTC in the stage channel.", ""),
    ]),
    ("discord", "d2", "Lantern Labs #announcements", "announcement", 0, 0, 0, [
        (90, "Lantern Labs #announcements", "v0.9 is out. Changelog in the docs.", ""),
        (23, "Lantern Labs #announcements", "Grant round 4: applications are due by 8 January. Small grants up to $5k. "
             "Previous grantees can apply again.", ""),
    ]),
    ("discord", "d3", "Quill Protocol #announcements", "announcement", 0, 0, 0, [
        (22, "Quill Protocol #announcements", "Testnet winners announced, see the list. Claim portal is open for 7 days.", ""),
        (8, "Quill Protocol #announcements", "Community call recording is up.", ""),
    ]),
    ("discord", "d4", "Side Project #general", "group", 0, 0, 6, [
        (15, "wren", "pushed the fix, can someone look", ""),
        (14, "ME", "looking now", "o"),
        (3, "wren", "@sam did the deploy go out? I need to tell the client either way before 5.", "m"),
    ]),
]

# What the rules would hand to the model, already judged, so the demo needs no model.
VERDICTS = {
    ("telegram", "t1"): ("money", "Send Ines your wallet address for the prize", "Finance closes the payout batch on Friday 18:00 UTC.", 3, 43),
    ("telegram", "t16"): ("reply", "Send Bisi the Lantern grant budget spreadsheet", "She wants to check the numbers before Thursday's call.", 2, 60),
    ("telegram", "t2"): ("reply", "Tell Tunde which day you can pair on the indexer", "He asked two days ago and you have not answered.", 2, None),
    ("telegram", "t4"): ("mention", "Add the demo video link to your Harbor Hack submission", "The team cannot score it without one.", 3, None),
    ("telegram", "t5"): ("deadline", "Harbor Hack submissions close Sunday 23:59 UTC", "No extensions this time.", 2, 180),
    ("telegram", "t7"): ("result", "You placed 7th in Quill testnet: claim within 7 days", "Unclaimed rewards return to the pool.", 3, 146),
    ("telegram", "t9"): ("money", "Send Jo your share of the rent by tomorrow evening", "The landlord wants it early.", 3, 30),
    ("telegram", "t13"): ("mention", "Review Noor's pricing section today", "She ships tomorrow morning.", 2, 14),
    ("discord", "d2"): ("deadline", "Lantern Labs grant round 4: apply by 8 January", "Small grants up to $5k; you can apply again.", 1, 300),
    ("discord", "d4"): ("mention", "Tell wren whether the deploy went out", "They have to tell the client before 5.", 3, 2),
}

SUMMARIES = {
    "t4": "Faucet was rate limited and is back. Closing call time being confirmed.",
    "t6": "Token-launch speculation and greetings. Nothing for you.",
    "t8": "Meetup on the 9th moved to the hub on Admiralty Way.",
    "t10": "Giveaways and promotions.",
    "t12": "Repeated mint alerts.",
    "t11": "Quiet since new year.",
    "d1": "Submission deadline restated; closing call today 16:00 UTC.",
    "d3": "Winners list and a call recording.",
}

PROPOSALS = [
    ("telegram", "t10", "mute", "", "91,000 members, 5 promotional posts in two days, you have never written here."),
    ("telegram", "t10", "archive", "", "Nothing in it has needed you."),
    ("telegram", "t12", "mute", "", "The same alert three times in two days."),
    ("telegram", "t11", "archive", "", "Three messages in five weeks; you last wrote in 2023."),
    ("telegram", "t6", "mute", "", "22,400 members, mostly price chatter; the news channel carries the announcements."),
    ("telegram", "t4", "folder", "Hackathons", "Harbor Hack group and channel belong together."),
    ("telegram", "t5", "folder", "Hackathons", "Harbor Hack group and channel belong together."),
    ("telegram", "t7", "folder", "Projects", "Announcements you act on."),
    ("telegram", "t3", "folder", "People", "Family and friends."),
    ("telegram", "t9", "folder", "People", "Family and friends."),
]


def load(db):
    """Fill an empty database with the sample inbox."""
    store.reset(db)
    now = time.time()
    store.put(db, "me", ME)
    read = 0
    for source, chat_id, title, kind, muted, archived, members, messages in CHATS:
        store.upsert_chat(db, source, chat_id, title=title, kind=kind, muted=muted, archived=archived, members=members,
                          unread=sum(1 for m in messages if "o" not in m[3] and m[0] < 48),
                          summary=SUMMARIES.get(chat_id, ""), summary_ts=now)
        for n, (hours, sender, text, marks) in enumerate(messages, 1):
            store.add_message(db, source, chat_id, n, None if sender == "ME" else sender, sender, text, now - hours * H,
                              is_out="o" in marks, mentions_me="m" in marks)
            read += 1
        verdict = VERDICTS.get((source, chat_id))
        if verdict:
            incoming = [(n, m) for n, m in enumerate(messages, 1) if "o" not in m[3]]
            # Quote the message that named you when there is one; otherwise the latest incoming.
            n, last = ([pair for pair in incoming if "m" in pair[1][3]] or incoming)[-1]
            kind_, title_, why, urgency, due_hours = verdict
            db.execute(
                "INSERT INTO items (source, chat_id, msg_id, kind, title, why, quote, sender, due_ts, urgency, judged_by, created_ts, notified)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (source, chat_id, str(n), kind_, title_, why, last[2], last[1],
                 now + due_hours * H if due_hours else None, urgency, "model", now - last[0] * H))
    db.execute("UPDATE messages SET triaged=1")
    for source, chat_id, action, value, reason in PROPOSALS:
        db.execute("INSERT INTO proposals (source, chat_id, action, value, reason, created_ts) VALUES (?,?,?,?,?,?)",
                   (source, chat_id, action, value, reason, now))
    db.commit()
    store.put(db, "read_total", read)
    store.put(db, "sent_to_model", len(VERDICTS) + 6)
    store.put(db, "demo_loaded", now)
    store.note(db, "wake", "Woke on schedule")
    store.note(db, "sync", f"Read {read} messages in {len(CHATS)} chats. {len(VERDICTS) + 6} went to the model. {len(VERDICTS)} need you.")
    store.note(db, "sleep", "Nothing left to do. Asleep.")

# An invented Box account for the sample: name, folder, size in bytes, days since it was changed.
BOX = [
    ("Lantern grant budget v3.xlsx", "Grants", 48_200, 6),
    ("Lantern grant application round 4.docx", "Grants", 212_400, 9),
    ("Harbor Hack demo script.pdf", "Hackathons", 96_800, 3),
    ("Harbor Hack pitch deck.pdf", "Hackathons", 2_340_000, 2),
    ("Invoice 0042 Side Project.pdf", "Invoices", 71_300, 12),
    ("Sam Okafor CV 2026.pdf", "Personal", 184_000, 40),
    ("Flat rent agreement.pdf", "Personal", 311_500, 300),
    ("Indexer design notes.md", "Lantern Labs", 14_900, 5),
]


def box_search(words: str, limit=4) -> list:
    """Search the invented Box by how many of the words a file name holds."""
    wanted = {w.lower() for w in words.split() if len(w) > 1}
    scored = []
    for n, (name, folder, size, days) in enumerate(BOX):
        hits = sum(1 for w in wanted if w in name.lower() or w in folder.lower())
        if hits:
            scored.append((-hits, days, {"id": str(900000 + n), "name": name, "size": size, "folder": folder,
                                         "modified": time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))}))
    return [entry for _, _, entry in sorted(scored, key=lambda s: s[:2])][:limit]


DRAFTS = {
    "t16": "Hi Bisi, here is the budget spreadsheet. Shout if any of the numbers look off before Thursday.",
    "t1": "Hi Ines, thanks for chasing this. I'll send the wallet address in the next hour, well before Friday's cut-off.",
    "t2": "Hey Tunde, sorry for the slow reply. Thursday afternoon works for me. Does 15:00 suit you?",
    "t4": "Thanks Lena, adding the demo video link to the form now.",
    "t9": "Hi Jo, sending my share tonight.",
    "t13": "Hi Noor, yes. I'll go through the pricing section this afternoon and send notes before you ship.",
    "d4": "Yes, the deploy went out at 14:10 and the health check is green. You can tell the client it's live.",
}

ARRIVALS = [
    ("telegram", "t14", "Femi (Harbor mentor)", "Quick one: can you present second on the closing call instead of fourth? Need a yes or no in the next hour.",
     "reply", "Tell Femi whether you can present second on the closing call", "He needs a yes or no within the hour.", 3),
    ("telegram", "t15", "Rosa Lindqvist", "Loved the write-up. Are you free for a 20 minute chat next week about a contract role?",
     "reply", "Answer Rosa about a call next week for a contract role", "A direct offer of work.", 2),
]


def tick(db):
    """One simulated wake: a new message arrives and is sorted."""
    now = time.time()
    index = store.bump(db, "demo_tick") - 1
    if index >= len(ARRIVALS):
        store.note(db, "wake", "Woke when you pressed the button")
        store.note(db, "sync", "Read 14 new messages. None of them need you.")
        store.note(db, "sleep", "Asleep again.")
        store.bump(db, "read_total", 14)
        return 0
    source, chat_id, title, text, kind, item_title, why, urgency = ARRIVALS[index]
    store.upsert_chat(db, source, chat_id, title=title, kind="dm", unread=1, members=2)
    store.add_message(db, source, chat_id, 1, title, title, text, now - 60)
    db.execute("UPDATE messages SET triaged=1")
    db.execute(
        "INSERT OR IGNORE INTO items (source, chat_id, msg_id, kind, title, why, quote, sender, due_ts, urgency, judged_by, created_ts, notified)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
        (source, chat_id, "1", kind, item_title, why, text, title, None, urgency, "model", now))
    db.commit()
    DRAFTS.setdefault(chat_id, "Yes, that works for me." if index == 0 else "Hi Rosa, thank you. I'd like that: Tuesday or Wednesday afternoon?")
    store.bump(db, "read_total", 23)
    store.bump(db, "sent_to_model", 2)
    store.note(db, "wake", "Woke when you pressed the button")
    store.note(db, "sync", "Read 23 new messages. 2 went to the model. 1 needs you.")
    store.note(db, "sleep", "Asleep again.")
    return 1
