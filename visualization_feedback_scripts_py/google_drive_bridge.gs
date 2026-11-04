/**
 * Private webhook for the TeachCL Streamlit app.
 * Paste this file into a Google Apps Script project owned by the researcher.
 */

function doPost(event) {
  try {
    var request = JSON.parse(event.postData.contents || "{}");
    var properties = PropertiesService.getScriptProperties();
    var expectedToken = properties.getProperty("ARCHIVE_TOKEN") || "";
    var rootFolderId = properties.getProperty("ROOT_FOLDER_ID") || "";

    if (!expectedToken || !rootFolderId || !constantTimeEquals_(request.token, expectedToken)) {
      return jsonResponse_({ ok: false, error: "unauthorized" });
    }

    if (request.action === "allocate_participant_id") {
      return jsonResponse_({ ok: true, participant_id: allocateParticipantId_(properties) });
    }

    if (!["content", "analysis", "feedback"].includes(request.kind)) {
      return jsonResponse_({ ok: false, error: "invalid_record_type" });
    }
    if (!/^[a-f0-9]{32}$/.test(request.session_id || "") || !request.record) {
      return jsonResponse_({ ok: false, error: "invalid_record" });
    }

    var rootFolder = DriveApp.getFolderById(rootFolderId);
    var targetFolder = getOrCreateFolder_(rootFolder, request.kind);
    var participantId = String(request.record.participant_id || "00");
    var stem = request.kind + "_" + participantId + "_" + request.session_id;
    var savedNames;

    if (request.kind === "feedback") {
      if (typeof request.record.feedback_text !== "string" ||
          typeof request.record.chart_base64 !== "string") {
        return jsonResponse_({ ok: false, error: "invalid_feedback_record" });
      }
      var feedbackName = stem + ".txt";
      var chartName = stem + ".png";
      upsertTextFile_(targetFolder, feedbackName, request.record.feedback_text);
      upsertBlobFile_(targetFolder, chartName, request.record.chart_base64, "image/png");
      savedNames = [feedbackName, chartName];
    } else {
      var content = request.kind === "content"
        ? formatConversation_(request.record)
        : JSON.stringify(request.record, null, 2);
      if (content.length > 9 * 1024 * 1024) {
        return jsonResponse_({ ok: false, error: "record_too_large" });
      }
      var fileName = stem + ".txt";
      upsertTextFile_(targetFolder, fileName, content);
      savedNames = [fileName];
    }

    return jsonResponse_({ ok: true, names: savedNames });
  } catch (error) {
    console.error("Research archive failed: " + error.message);
    return jsonResponse_({ ok: false, error: "archive_failed" });
  }
}

function allocateParticipantId_(properties) {
  var lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    var lastNumber = parseInt(properties.getProperty("LAST_PARTICIPANT_NUMBER") || "0", 10);
    if (!isFinite(lastNumber) || lastNumber < 0) lastNumber = 0;
    var nextNumber = lastNumber + 1;
    properties.setProperty("LAST_PARTICIPANT_NUMBER", String(nextNumber));
    return nextNumber < 10 ? "0" + nextNumber : String(nextNumber);
  } finally {
    lock.releaseLock();
  }
}

function formatConversation_(record) {
  var lines = [
    "Participant: " + (record.participant_id || ""),
    "Session: " + (record.session_id || ""),
    "Created: " + (record.created_at || ""),
    "Status: " + (record.status || ""),
    ""
  ];
  (record.messages || []).forEach(function(message) {
    lines.push("[" + (message.timestamp || "") + "] " + String(message.role || "").toUpperCase());
    lines.push(message.content || "");
    lines.push("");
  });
  return lines.join("\n");
}

function upsertTextFile_(folder, name, content) {
  var files = folder.getFilesByName(name);
  if (files.hasNext()) {
    files.next().setContent(content);
  } else {
    folder.createFile(name, content, "text/plain");
  }
}

function upsertBlobFile_(folder, name, base64Content, mimeType) {
  var files = folder.getFilesByName(name);
  while (files.hasNext()) files.next().setTrashed(true);
  var bytes = Utilities.base64Decode(base64Content);
  folder.createFile(Utilities.newBlob(bytes, mimeType, name));
}

function getOrCreateFolder_(parent, name) {
  var lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    var folders = parent.getFoldersByName(name);
    return folders.hasNext() ? folders.next() : parent.createFolder(name);
  } finally {
    lock.releaseLock();
  }
}

function constantTimeEquals_(provided, expected) {
  if (typeof provided !== "string" || provided.length !== expected.length) return false;
  var difference = 0;
  for (var i = 0; i < expected.length; i++) {
    difference |= provided.charCodeAt(i) ^ expected.charCodeAt(i);
  }
  return difference === 0;
}

function jsonResponse_(payload) {
  return ContentService.createTextOutput(JSON.stringify(payload))
    .setMimeType(ContentService.MimeType.JSON);
}
