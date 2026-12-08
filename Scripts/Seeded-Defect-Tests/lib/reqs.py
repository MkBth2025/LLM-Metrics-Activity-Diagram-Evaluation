# Required actions (A) and conditions (C) derived from each story's meaning.
# basis: "Explicit" = stated in the story; "Implied" = necessarily entailed by an explicit action.
# pat: regex used only to PROPOSE candidate labels; every match is reviewed manually.
# primary: the action planned as the removal target for mutation testing.
R = {
 12: dict(primary="A1", items=[
   ("A1", "Action", "Notify the player about new shop items", "Explicit", r"notif|alert"),
   ("C1", "Condition", "New shop items are available", "Explicit", r"new (shop )?items?|inventory update|shop.*update")]),
 18: dict(primary="A1", items=[
   ("A1", "Action", "Send a reminder to the user", "Explicit", r"remind"),
   ("C1", "Condition", "User is not progressing toward milestones", "Explicit", r"progress|behind")]),
 25: dict(primary="A1", items=[
   ("A1", "Action", "Site admin approves the help-wanted ad", "Explicit", r"approv"),
   ("A2", "Action", "Publish the ad", "Explicit", r"publish"),
   ("C1", "Condition", "Ad is approved (publication only after approval)", "Explicit", r"approv|quality|meets")]),
 29: dict(primary="A1", items=[
   ("A1", "Action", "Notify the user of the late return", "Explicit", r"notif|notice"),
   ("C1", "Condition", "Book is returned late", "Explicit", r"late|overdue|due date")]),
 32: dict(primary="A1", items=[
   ("A1", "Action", "Update the FABS submission to reflect the new publish status", "Explicit", r"publish status|reflect|state"),
   ("C1", "Condition", "Publish status has changed", "Explicit", r"status.*chang|chang.*status")]),
 44: dict(primary="A1", items=[
   ("A1", "Action", "Award a badge to the user", "Explicit", r"badge"),
   ("C1", "Condition", "User achieves a milestone", "Explicit", r"milestone")]),
 57: dict(primary="A1", items=[
   ("A1", "Action", "Send the notification to all users", "Explicit", r"send|dispatch|broadcast|notif"),
   ("C1", "Condition", "A technical issue is occurring", "Explicit", r"technical issue")]),
 67: dict(primary="A1", items=[
   ("A1", "Action", "User submits an account-reactivation request", "Explicit", r"reactivat"),
   ("C1", "Condition", "Profile/account is blocked", "Explicit", r"block")]),
 105: dict(primary="A1", items=[
   ("A1", "Action", "Restrict access to paid content", "Explicit", r"restrict|deny|block"),
   ("A2", "Action", "Grant access to paid content", "Implied", r"grant|display paid content"),
   ("C1", "Condition", "Payment has been made", "Explicit", r"pa(id|yment)")]),
 130: dict(primary="A1", items=[
   ("A1", "Action", "Add the patron/request to the book's waiting list", "Explicit", r"(add|append).*(wait|list)|waiting list"),
   ("A2", "Action", "Maintain the waiting list (save/update/remove entries)", "Explicit", r"save|update|remove|maintain"),
   ("C1", "Condition", "Book is unavailable", "Explicit", r"availab")]),
 58: dict(primary="A1", items=[
   ("A1", "Action", "Admin sets the limit on simultaneous cryptocurrency purchases", "Explicit", r"limit|maximum|max"),
   ("A2", "Action", "Enforce the limit on a purchase (block/allow)", "Implied", r"reject|block|allow|exceed|limit")]),
 69: dict(primary="A1", items=[
   ("A1", "Action", "Display the leaderboard with other users' progress", "Explicit", r"leaderboard|rank"),
   ("A2", "Action", "Compare the user's progress with others", "Explicit", r"compar|highlight|position")]),
 87: dict(primary="A1", items=[
   ("A1", "Action", "Display cryptocurrency growth trends", "Explicit", r"trend|chart|growth")]),
 89: dict(primary="A2", items=[
   ("A1", "Action", "Enter search keywords or a title", "Explicit", r"keyword|title|query"),
   ("A2", "Action", "Search reports and datasets", "Explicit", r"search"),
   ("A3", "Action", "Present the matching results", "Implied", r"result|display|show")]),
 91: dict(primary="A1", items=[
   ("A1", "Action", "Display information about students enrolled in the teacher's courses", "Explicit", r"student")]),
 94: dict(primary="A1", items=[
   ("A1", "Action", "Set a daily milestone", "Explicit", r"daily"),
   ("A2", "Action", "Set a weekly milestone", "Explicit", r"weekly")]),
 95: dict(primary="A2", items=[
   ("A1", "Action", "Choose the currency for an asset", "Explicit", r"currenc"),
   ("A2", "Action", "Store the asset in the chosen currency", "Explicit", r"store|save|deposit")]),
 122: dict(primary="A1", items=[
   ("A1", "Action", "Share health progress with others", "Explicit", r"shar|publish|post")]),
 137: dict(primary="A1", items=[
   ("A1", "Action", "Identify top-performing students per course", "Explicit", r"top|identify|rank")]),
 145: dict(primary="A1", items=[
   ("A1", "Action", "Update the password", "Explicit", r"update|change"),
   ("A2", "Action", "Prevent reuse of recent passwords", "Explicit", r"reus|history|recent")]),
 # ---- fork/join sample
 53: dict(primary="A1", items=[
   ("A1", "Action", "Search the external trusted systems", "Explicit", r"external|trusted"),
   ("A2", "Action", "Present external items within our system's search results", "Explicit", r"result|display|present|unified")]),
 76: dict(primary="A1", items=[
   ("A1", "Action", "Schedule a system-wide message for a time period", "Explicit", r"schedul|period|time"),
   ("A2", "Action", "Display the message system-wide during the scheduled period", "Explicit", r"display|show")]),
 99: dict(primary="A1", items=[
   ("A1", "Action", "Apply the updated shared dataset types to my app's dataset instances", "Explicit", r"updat|apply|upgrade"),
   ("A2", "Action", "Leave other apps' dataset instances unchanged", "Explicit", r"other app|unchanged|preserve|external"),
   ("C1", "Condition", "Upon deployment of the app", "Explicit", r"deploy"),
   ("C2", "Condition", "Instance was created by my app (not another app)", "Explicit", r"created by|my app|this app|owned|other app")]),
 118: dict(primary="A1", items=[
   ("A1", "Action", "Generate D Files from FABS and FPDS data", "Explicit", r"generat"),
   ("A2", "Action", "Validate the D Files", "Explicit", r"validat")]),
 141: dict(primary="A1", items=[
   ("A1", "Action", "Provide an admin view of attendee registration status", "Explicit", r"admin|view|dashboard|registration"),
   ("A2", "Action", "Track attendance", "Explicit (so-that clause)", r"attend|present"),
   ("A3", "Action", "Track refunds", "Explicit (so-that clause)", r"refund"),
   ("A4", "Action", "Track no-shows", "Explicit (so-that clause)", r"no-?show|absent")]),
}
