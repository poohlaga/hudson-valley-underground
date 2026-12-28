/**
 * Concert Calendar Sync
 *
 * Setup: In your Google Sheet, go to Extensions > Apps Script, paste this
 * entire file, save, then run installTrigger() once to authorize it.
 * After that, checking the "Attending" box on any row automatically creates
 * a Google Calendar event.
 */

function installTrigger() {
  // Remove any existing onEdit triggers for this script to avoid duplicates
  ScriptApp.getProjectTriggers().forEach(function(t) {
    if (t.getHandlerFunction() === "onAttendingCheck") {
      ScriptApp.deleteTrigger(t);
    }
  });
  ScriptApp.newTrigger("onAttendingCheck")
    .forSpreadsheet(SpreadsheetApp.getActive())
    .onEdit()
    .create();
  SpreadsheetApp.getActive().toast("✅ Calendar sync installed. Check any Attending box to add to calendar.");
}

function onAttendingCheck(e) {
  var range = e.range;
  var sheet = range.getSheet();

  // Only act on column F (Attending), data rows only
  var headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
  var attendingCol = headers.indexOf("Status") + 1;
  if (attendingCol === 0 || range.getColumn() !== attendingCol || range.getRow() === 1) return;

  // Only act when status is set to "Going"
  if (e.value !== "Going") return;

  var row = range.getRow();
  var data = sheet.getRange(row, 1, 1, headers.length).getValues()[0];
  var venue      = data[headers.indexOf("Venue")];
  var artist     = data[headers.indexOf("Artist")];
  var dateStr    = data[headers.indexOf("Date")];
  var support    = data[headers.indexOf("Support")];
  var ticketLink = data[headers.indexOf("Ticket Link")];

  var eventDate = parseEventDate(String(dateStr));
  if (!eventDate) {
    SpreadsheetApp.getActive().toast("⚠️ Couldn't parse date \"" + dateStr + "\" — add to calendar manually.");
    return;
  }

  var title = artist + " @ " + venue;
  var descParts = [];
  if (support)    descParts.push("Support: " + support);
  if (ticketLink) descParts.push("Tickets: " + ticketLink);
  var description = descParts.join("\n");

  try {
    var cal = CalendarApp.getDefaultCalendar();
    // Daryl's House dates include a time ("Wednesday 5.6 @ 7:00PM") — create timed event
    if (/\d+:\d+\s*(AM|PM)/i.test(String(dateStr))) {
      var end = new Date(eventDate.getTime() + 2 * 60 * 60 * 1000); // assume 2-hour show
      cal.createEvent(title, eventDate, end, {description: description, location: venue});
    } else {
      cal.createAllDayEvent(title, eventDate, {description: description, location: venue});
    }
    SpreadsheetApp.getActive().toast("📅 Added to calendar: " + title);
  } catch (err) {
    SpreadsheetApp.getActive().toast("❌ Error adding to calendar: " + err.message);
  }
}

function parseEventDate(dateStr) {
  if (!dateStr) return null;
  dateStr = dateStr.trim();

  // ISO: "2026-05-07" or "2026-05-07T20:00:00"
  if (/^\d{4}-\d{2}-\d{2}/.test(dateStr)) {
    return new Date(dateStr.substring(0, 10) + "T12:00:00");
  }

  // Daryl's House: "Wednesday 5.6 @ 7:00PM"
  var m = dateStr.match(/(\d+)\.(\d+)\s*@\s*(\d+):(\d+)\s*(AM|PM)/i);
  if (m) {
    var month = parseInt(m[1]) - 1;
    var day   = parseInt(m[2]);
    var hours = parseInt(m[3]);
    var mins  = parseInt(m[4]);
    if (m[5].toUpperCase() === "PM" && hours < 12) hours += 12;
    if (m[5].toUpperCase() === "AM" && hours === 12) hours = 0;
    var year = new Date().getFullYear();
    var d = new Date(year, month, day, hours, mins);
    if (d < new Date()) d.setFullYear(year + 1);
    return d;
  }

  // Formats that include a year: "May 7 2026", "Friday, May 8, 2026", "Wed May 6, 2026", "May 8, 2026"
  var d = new Date(dateStr);
  if (!isNaN(d.getTime()) && d.getFullYear() > 2020) return d;

  // No-year formats: "Saturday May 9", "Wed May 6", "May 3"
  var year = new Date().getFullYear();
  d = new Date(dateStr + " " + year);
  if (!isNaN(d.getTime())) {
    if (d < new Date()) d.setFullYear(year + 1);
    return d;
  }

  return null;
}
