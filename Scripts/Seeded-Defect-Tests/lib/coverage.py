# Manually reviewed coverage. Key: (diagram_id, req_id) -> (status, [exact labels], note)
# status: "Covered" | "Ambiguous" | "Missing". Labels are matched exactly against node labels;
# whether a condition is carried by a Decision or by a trigger Action is derived from the node type.
C, A, M = "Covered", "Ambiguous", "Missing"
COV = {}
def put(did, rid, st, labels=(), note=""):
    COV[(did, rid)] = (st, list(labels), note)

# ---------------- #12 notify player of new shop items | C1 new items available
put("S012-GPT","A1",C,["Send notification to player"])
put("S012-GPT","C1",C,["New shop items become available"],"Condition appears only as the triggering step; the diagram's decision tests a different, generated condition (notifications enabled).")
for k,(a,c) in {"CLA":("Send notification to player","New shop items available?"),"DSK":("Notify player","New items available?"),
               "GEM":("Send notification to player","Are new shop items available?"),"GRK":("Send notification to player","New items available?")}.items():
    put(f"S012-{k}","A1",C,[a]); put(f"S012-{k}","C1",C,[c])
# ---------------- #18 reminder | C1 not progressing
for k,(a,c) in {"GPT":("Send reminder to user","Is user progressing toward milestones?"),"CLA":("Send reminder to user","Is user progressing toward milestones?"),
               "DSK":("Send reminder to user","Is progress behind schedule?"),"GEM":("Send reminder to user","Is user progressing?"),
               "GRK":("Send reminder to user","Not progressing adequately?")}.items():
    put(f"S018-{k}","A1",C,[a]); put(f"S018-{k}","C1",C,[c])
# ---------------- #25 approve | publish | C1 approval before publication
for k,(a1,a2,c) in {"GPT":("Approve ad","Publish ad","Ad meets quality standards?"),"CLA":("Site admin approves the ad","System publishes the ad on the site","Ad meets quality standards?"),
                    "GEM":("Approve ad","Publish ad","Does ad meet quality standards?"),"GRK":("Approve the ad","Publish the ad","Meets quality standards?")}.items():
    put(f"S025-{k}","A1",C,[a1]); put(f"S025-{k}","A2",C,[a2])
    put(f"S025-{k}","C1",C,[c,a1],"Approval gate is expressed as a quality-standards decision whose yes-branch approves, then publishes.")
put("S025-DSK","A1",A,["Approve?"],"Approval exists only as the decision 'Approve?'; there is no approval action node.")
put("S025-DSK","A2",C,["Publish advertisement"])
put("S025-DSK","C1",C,["Approve?"])
# ---------------- #29 notify late return | C1 returned late
for k,(a,c) in {"GPT":("Send notification to user","Book returned late?"),"CLA":("Send notification to user","Is book returned late?"),
               "DSK":("System notifies user about late return","Returned after due date?"),"GEM":("Notify user of late return","Is the book returned late?"),
               "GRK":("Send notification to user(s)","Late returns found?")}.items():
    put(f"S029-{k}","A1",C,[a]); put(f"S029-{k}","C1",C,[c])
# ---------------- #32 reflect publish status | C1 status changed
for k,(a,c) in {"GPT":("Reflect updated publish status in submission","Publish status changed?"),"CLA":("Update publish status in submission record","Has publish status changed?"),
               "GEM":("Update submission state to reflect new publish status","Has publish status changed?"),"GRK":("Update Publish Status","Publish Status Changed?")}.items():
    put(f"S032-{k}","A1",C,[a]); put(f"S032-{k}","C1",C,[c])
put("S032-DSK","A1",A,['Set publish status to "Ready to Publish"','Set publish status to "Draft"','Set publish status to "Rejected"'],
    "Publish status is set from data completeness/validity; no step reflects a change of publish status coming from the update.")
put("S032-DSK","C1",M,[],"No decision on whether the publish status changed; 'Log publish status change' runs unconditionally.")
# ---------------- #44 award badge | C1 milestone achieved
for k,a in {"GPT":"Award badge to user","CLA":"Assign badge to user profile","DSK":"Award badge","GEM":"Award badge to User","GRK":"Award badge to user"}.items():
    put(f"S044-{k}","A1",C,[a]); put(f"S044-{k}","C1",C,["Milestone achieved?"])
# ---------------- #57 notify all users | C1 technical issue
trig = "Condition appears only as the triggering step (no decision tests it)."
put("S057-GPT","A1",C,["Send notification to all users"]); put("S057-GPT","C1",C,["Admin identifies a technical issue"],trig)
put("S057-CLA","A1",C,["System sends notification to all users"]); put("S057-CLA","C1",C,["Admin detects technical issue"],trig)
put("S057-DSK","A1",C,["Send notification to user","For each user"],"Per-user send inside a 'For each user' loop."); put("S057-DSK","C1",C,["Admin detects technical issue"],trig)
put("S057-GEM","A1",C,["System dispatches notifications to all users"]); put("S057-GEM","C1",C,["Technical issue occurs"],trig)
put("S057-GRK","A1",C,["Send broadcast notification"]); put("S057-GRK","C1",C,["Detect technical issue"],trig)
# ---------------- #67 reactivation request | C1 blocked
for k,(a,c) in {"GPT":("User submits reactivation request","Is profile blocked?"),"CLA":("User submits reactivation request","Is account blocked?"),
               "DSK":("User requests account reactivation","Profile blocked?"),"GEM":("Submit account reactivation request","Is profile blocked?"),
               "GRK":("Submit reactivation request","Is profile blocked?")}.items():
    put(f"S067-{k}","A1",C,[a]); put(f"S067-{k}","C1",C,[c])
# ---------------- #105 restrict | grant | C1 payment made
put("S105-GPT","A1",C,["Restrict access to content"]); put("S105-GPT","A2",C,["Grant access to content"]); put("S105-GPT","C1",C,["Has payment been made?"])
put("S105-CLA","A1",C,["Deny access to paid content"]); put("S105-CLA","A2",C,["Grant access to paid content"]); put("S105-CLA","C1",C,["Has user made payment?"])
put("S105-DSK","A1",A,["Prompt for payment","Display error"],"No explicit restrict/deny step; restriction is only implicit (unpaid paths never reach 'Grant access to content').")
put("S105-DSK","A2",C,["Grant access to content"]); put("S105-DSK","C1",C,["Payment completed?"])
put("S105-GEM","A1",C,["Restrict access to content"]); put("S105-GEM","A2",C,["Grant access to content"]); put("S105-GEM","C1",C,["Is payment made?"])
put("S105-GRK","A1",C,["Restrict access"]); put("S105-GRK","A2",C,["Grant access"]); put("S105-GRK","C1",C,["Has user paid?"])
# ---------------- #130 add to waiting list | maintain | C1 unavailable
put("S130-GPT","A1",C,["Add user to waiting list"]); put("S130-GPT","A2",C,["Save waiting list changes","Update waiting list order"]); put("S130-GPT","C1",C,["Book unavailable?"])
put("S130-CLA","A1",C,["Admin adds patron to waiting list"]); put("S130-CLA","A2",C,["Waiting list positions are updated","Admin saves changes to the system"]); put("S130-CLA","C1",C,["Book is available?"],"Condition tested in negated form (no-branch).")
put("S130-DSK","A1",C,["Add patron (name, contact)"]); put("S130-DSK","A2",C,["Save waiting list","Remove patron"])
put("S130-DSK","C1",M,[],"No availability check before adding a patron; the first decision is the generated 'Action?' menu.")
put("S130-GEM","A1",C,["Add patron to waiting list"]); put("S130-GEM","A2",C,["Save waiting list","Remove patron from waiting list"]); put("S130-GEM","C1",C,["Is book currently unavailable?"])
put("S130-GRK","A1",C,["Append patron to waiting list","Add patron to waiting list"])
put("S130-GRK","A2",A,["Record demand data","Update demand metrics"],"Only demand data is updated; no save/reorder/remove of the waiting list itself.")
put("S130-GRK","C1",C,["Book available?","Receive request for unavailable book"],"Condition tested in negated form (no-branch).")
# ---------------- #58 set limit | enforce limit
put("S058-GPT","A1",C,["Enter maximum number of cryptocurrencies allowed per simultaneous purchase","Save updated purchase limit policy"]); put("S058-GPT","A2",C,["Reject purchase request"])
put("S058-CLA","A1",C,["Enter maximum number of simultaneous cryptocurrency purchases allowed"]); put("S058-CLA","A2",C,["Block purchase request"])
put("S058-DSK","A1",C,["Admin configures the maximum number of simultaneous cryptocurrency purchases allowed per user (max limit)"]); put("S058-DSK","A2",C,["Reject the purchase"])
put("S058-GEM","A1",M,[],"No step sets the limit; the diagram only retrieves an existing one ('System retrieves admin-defined maximum purchase limit')."); put("S058-GEM","A2",C,["Block purchase to control risk exposure"])
put("S058-GRK","A1",C,["Enter max simultaneous crypto purchases limit","Update user's purchase limit in database"]); put("S058-GRK","A2",M,[],"The limit is configured but never applied to a purchase.")
# ---------------- #69 leaderboard | compare
put("S069-GPT","A1",C,["Display leaderboard with user's position"]); put("S069-GPT","A2",C,["Display detailed performance comparison"],"Comparison sits on an optional branch ('User wants more details?').")
put("S069-CLA","A1",C,["System displays leaderboard with rankings"]); put("S069-CLA","A2",C,["User compares their score with others"])
put("S069-DSK","A1",C,["Display leaderboard"]); put("S069-DSK","A2",A,["Retrieve user's own progress data","Retrieve other users' progress data"],"Own and others' data are retrieved and ranked, but no step compares or positions the user.")
put("S069-GEM","A1",C,["Display Leaderboard"]); put("S069-GEM","A2",C,["Compare progress with others"])
put("S069-GRK","A1",C,["Display leaderboard with user's position highlighted"]); put("S069-GRK","A2",C,["Compare own progress with others"])
# ---------------- #87 growth trends
for k,a in {"GPT":"Display growth trends","CLA":"Display growth trend chart/graph","DSK":"Display trend to user","GEM":"View growth trends","GRK":"Display growth trends to user"}.items():
    put(f"S087-{k}","A1",C,[a])
# ---------------- #89 keywords/title | search | results
put("S089-GPT","A1",C,["Input keyword(s)","Input title"]); put("S089-GPT","A2",C,["System searches reports and datasets"]); put("S089-GPT","A3",C,["Display list of matching reports and datasets"])
put("S089-CLA","A1",C,["Patron enters keyword or title"]); put("S089-CLA","A2",C,["System searches reports and datasets"]); put("S089-CLA","A3",C,["System displays list of matching results"])
put("S089-DSK","A1",C,["Enter keywords","Enter title"]); put("S089-DSK","A2",C,["System searches reports and datasets"]); put("S089-DSK","A3",C,["Display results"])
put("S089-GEM","A1",C,["Enter keywords or titles"]); put("S089-GEM","A2",C,["System searches for matching reports or datasets"]); put("S089-GEM","A3",C,["Display search results"])
put("S089-GRK","A1",C,["Enter keywords or title"]); put("S089-GRK","A2",C,["System performs search"]); put("S089-GRK","A3",C,["Display matching reports/datasets"])
# ---------------- #91 student info
put("S091-GPT","A1",C,["Display student information"]); put("S091-CLA","A1",C,["System displays student list with information"])
put("S091-DSK","A1",C,["Show enrolled student list","Display detailed student information"]); put("S091-GEM","A1",C,["System displays student information"])
put("S091-GRK","A1",C,["Display student list with details"])
# ---------------- #94 daily | weekly
put("S094-GPT","A1",C,["Enter daily milestone"]); put("S094-GPT","A2",C,["Enter weekly milestone"])
put("S094-CLA","A1",C,["User enters daily goal details"],"Daily and weekly are alternative branches; setting both needs the 'Set another milestone?' loop."); put("S094-CLA","A2",C,["User enters weekly goal details"])
put("S094-DSK","A1",C,["Enter daily milestone details"]); put("S094-DSK","A2",C,["Enter weekly milestone details"])
put("S094-GEM","A1",C,["Enter Daily Milestone Details","Save Daily Milestone"]); put("S094-GEM","A2",C,["Enter Weekly Milestone Details","Save Weekly Milestone"])
put("S094-GRK","A1",C,["Enter Daily Milestone Target"]); put("S094-GRK","A2",C,["Enter Weekly Milestone Target"])
# ---------------- #95 currency | store
put("S095-GPT","A1",C,["Select currency"]); put("S095-GPT","A2",C,["Store asset in selected currency"])
put("S095-CLA","A1",C,["User selects currency for asset storage"]); put("S095-CLA","A2",C,["System saves asset in selected currency"])
put("S095-DSK","A1",C,["Select currency from available list"]); put("S095-DSK","A2",C,["Store asset with chosen currency"])
put("S095-GEM","A1",C,["Choose target currency"]); put("S095-GEM","A2",C,["Store asset in selected currency balance"])
put("S095-GRK-R1","A1",C,["Choose Currency"]); put("S095-GRK-R1","A2",C,["Store Asset in Currency"])
# ---------------- #122 share
for k,a in {"GPT":"Share health progress","CLA":"Progress shared to social media","DSK":"Share Progress via Selected Method","GEM":"Publish health progress","GRK":"Publish progress"}.items():
    put(f"S122-{k}","A1",C,[a])
# ---------------- #137 top performers
for k,a in {"GPT":"Identify top-performing student(s)","CLA":"Identify top-performing students (e.g., top 10% or above threshold)",
            "DSK":"Create list of top-performing students","GEM":"System identifies top-performing students","GRK":"Identify top performers (e.g. top 10% or top 5)"}.items():
    put(f"S137-{k}","A1",C,[a])
# ---------------- #145 update | no reuse
put("S145-GPT","A1",C,["System updates password"]); put("S145-GPT","A2",C,["System checks password policy and recent password history","Display error: recent passwords cannot be reused"])
put("S145-CLA","A1",C,["System updates password"]); put("S145-CLA","A2",C,["System checks password history",'Display error message "Password was recently used. Please choose a different password."'])
put("S145-DSK","A1",C,["Update password in system"]); put("S145-DSK","A2",C,["System checks if new password is in recent password history",'Display error: "You cannot reuse a recent password. Please choose a different one"'])
put("S145-GEM","A1",C,["Update password in database"]); put("S145-GEM","A2",C,["System checks password history",'Show error "Cannot reuse recent passwords"'])
put("S145-GRK","A1",C,["Update password"]); put("S145-GRK","A2",C,["Show error - Cannot reuse recent passwords"])

# ================= fork/join sample
put("F053-GPT","A1",C,["System sends query to external trusted systems"]); put("F053-GPT","A2",C,["Display searchable results in the system"])
put("F053-CLA","A1",C,["Query external trusted systems via API"]); put("F053-CLA","A2",C,["Display unified search results to staff"])
put("F053-DSK","A1",C,["Send query to external trusted systems"]); put("F053-DSK","A2",C,["Display unified search results"])
put("F053-GEM","A1",C,["Query external trusted systems"]); put("F053-GEM","A2",C,["Display unified search results"])
put("F053-GRK","A1",C,["Query trusted external systems"]); put("F053-GRK","A2",C,["Display unified search results"])
put("F076-GPT","A1",C,["Set display start time","Set display end time","Save scheduled message"]); put("F076-GPT","A2",C,["System displays message during specified time period"])
put("F076-CLA","A1",C,["Sets start date and time for message display","Sets end date and time for message display","Saves scheduled message"]); put("F076-CLA","A2",C,["System displays message to users","Current time is within scheduled period?"])
put("F076-DSK","A1",C,["Set start and end time of display period","Save schedule"]); put("F076-DSK","A2",C,["Display system-wide message to all users","Current time is within scheduled period?"])
put("F076-GEM","A1",C,["Set start time for message display","Set end time for message display","Submit scheduled message"]); put("F076-GEM","A2",C,["Display message to users during specified time period"])
put("F076-GRK","A1",C,["Set start date and time","Set end date and time","Save message schedule to database"]); put("F076-GRK","A2",C,["Activate display during specified period"])
put("F099-GPT","A1",C,["Migrate instance to updated shared dataset type"]); put("F099-GPT","A2",C,["Leave dataset instance unchanged"])
put("F099-GPT","C1",C,["Deploy app update"],"Trigger step, not a decision."); put("F099-GPT","C2",C,["Instance created by this app?"])
put("F099-CLA","A1",C,["Apply Updated Shared Dataset Types to App's Dataset Instances"]); put("F099-CLA","A2",C,["Preserve Dataset Instances from Other Apps Unchanged"])
put("F099-CLA","C1",C,["App Developer Deploys Application"],"Trigger step, not a decision.")
put("F099-CLA","C2",A,["System Identifies Dataset Instances Created by the App","Identify Dataset Instances from Other Apps"],"Ownership is handled by identification steps (one in a parallel branch); no decision evaluates it per instance.")
put("F099-DSK","A1",C,["Update instance to reference updated shared dataset type"]); put("F099-DSK","A2",C,["Preserve existing shared dataset type (no change)"])
put("F099-DSK","C1",C,["Deployment initiated by app developer"],"Trigger step, not a decision."); put("F099-DSK","C2",C,["Instance created by this app?"])
put("F099-GEM","A1",C,["Update instance to use updated shared dataset type"]); put("F099-GEM","A2",C,["Leave instance unchanged"])
put("F099-GEM","C1",C,["Initiate app deployment"],"Trigger step, not a decision."); put("F099-GEM","C2",C,["Created by this app?"])
put("F099-GRK","A1",C,["Update instance to use new shared dataset type"]); put("F099-GRK","A2",C,["Leave instance unchanged"])
put("F099-GRK","C1",C,["Deploy app with updated shared dataset types"],"Trigger step, not a decision."); put("F099-GRK","C2",C,["Instance created by this app?"])
put("F118-GPT","A1",C,["Generate D Files from FABS and FPDS data"]); put("F118-GPT","A2",C,["Apply agency validation rules"])
put("F118-CLA","A1",C,["Generate D File from aggregated data"]); put("F118-CLA","A2",C,["Run schema validation on D File"])
put("F118-DSK-R1","A1",C,["Generate D Files"]); put("F118-DSK-R1","A2",C,["Validate D Files"])
put("F118-GEM","A1",C,["Generate D Files from FABS and FPDS data"]); put("F118-GEM","A2",C,["Validate generated D Files"])
put("F118-GRK","A1",C,["Generate D Files"]); put("F118-GRK","A2",C,["Run Validation Checks"])
put("F141-GPT","A1",C,["Open admin view","Display attendee list with registration status"]); put("F141-GPT","A2",C,["Monitor attendance status"]); put("F141-GPT","A3",C,["Monitor refund status"]); put("F141-GPT","A4",C,["Monitor no-show status"])
put("F141-CLA","A1",C,["Training Coordinator accesses Admin View","System loads Attendee Registration Dashboard"]); put("F141-CLA","A2",C,["View Attendance Status"]); put("F141-CLA","A3",C,["View Refund Status"]); put("F141-CLA","A4",C,["View No-Show Status"])
put("F141-DSK","A1",C,["Navigates to Registration Tracking Admin View","System fetches and displays list of attendee registrations with statuses (Registered, Attended, No-show, Refund Requested, Refunded)"])
put("F141-DSK","A2",C,["Update status to Attended"]); put("F141-DSK","A3",C,["Update status to Refunded"]); put("F141-DSK","A4",C,["Update status to No-show"])
put("F141-GEM","A1",C,["Navigate to Attendee Registration View","System loads Attendee Statuses"]); put("F141-GEM","A2",C,["Monitor Present and Registered Attendees"],"Attendance, refunds and no-shows are mutually exclusive branches of one choice.")
put("F141-GEM","A3",C,["Monitor Refund Requests and Processed Refunds"]); put("F141-GEM","A4",C,["Monitor Registered but Absent Attendees"])
put("F141-GRK","A1",C,["Access Admin View","Load Attendee Registrations"]); put("F141-GRK","A2",C,["Record Attendance"]); put("F141-GRK","A3",C,["Issue Refund"]); put("F141-GRK","A4",C,["Record No-Show"])

# Generated decisions that implement an implied check for a required action (not story conditions)
SUPPORT = {
 ("S058-GPT","Selected cryptocurrencies <= configured limit?"):"A2", ("S058-CLA","User has reached simultaneous purchase limit?"):"A2",
 ("S058-DSK","Current count < max limit?"):"A2", ("S058-GEM","Number of cryptocurrencies <= maximum limit?"):"A2",
 ("S145-GPT","New password reused recently?"):"A2", ("S145-CLA","Password was recently used?"):"A2", ("S145-DSK","New password in recent history?"):"A2",
 ("S145-DSK","New password in recent history? OR Passwords do not match?"):"A2", ("S145-GEM","Is new password in recent history?"):"A2", ("S145-GRK","New password used recently?"):"A2",
 ("F076-CLA","Current time is within scheduled period?"):"A2", ("F076-DSK","Current time is within scheduled period?"):"A2",
 ("S089-GPT","Search by keyword or title?"):"A1", ("S089-DSK","Search by?"):"A1",
 ("S094-CLA","Select milestone type?"):"A1/A2", ("S094-DSK","Set daily milestones?"):"A1", ("S094-DSK","Set weekly milestones?"):"A2",
 ("S094-GEM","Set Daily Milestone?"):"A1", ("S094-GEM","Set Weekly Milestone?"):"A2",
 ("S057-DSK","For each user"):"A1", ("S105-CLA","Payment successful?"):"C1 (refines payment outcome)", ("S105-DSK","Payment successful?"):"C1 (refines payment outcome)",
 ("F141-GEM","Select Status Type"):"A2/A3/A4", ("F141-GEM","Refunds"):"A3",
}
