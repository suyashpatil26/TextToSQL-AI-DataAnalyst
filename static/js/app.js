
const fileInput = document.getElementById("file-input");
const browseButton = document.getElementById("browse-button");
const uploadArea = document.getElementById("upload-area");
const uploadButton = document.getElementById("upload-button");

const fileInformation = document.getElementById("file-information");
const fileName = document.getElementById("file-name");
const fileSize = document.getElementById("file-size");

const uploadMessage = document.getElementById("upload-message");
const questionMessage = document.getElementById("question-message");

const askButton = document.getElementById("ask-button");
const questionInput = document.getElementById("question-input");

const resultsSection = document.getElementById("results-section");
const sqlOutput = document.getElementById("sql-output");
const resultsTable = document.getElementById("results-table");
const resultCount = document.getElementById("result-count");

let selectedFile = null;


// --------------------------------------------------
// MESSAGE HANDLER
// --------------------------------------------------

function showMessage(element, message, type) {

    element.textContent = message;
    element.className = `message visible ${type}`;

}


function hideMessage(element) {

    element.textContent = "";
    element.className = "message";

}


// --------------------------------------------------
// FILE SIZE FORMATTER
// --------------------------------------------------

function formatFileSize(bytes) {

    if (bytes < 1024) {
        return bytes + " B";
    }

    return (bytes / 1024).toFixed(2) + " KB";

}


// --------------------------------------------------
// FILE SELECTION
// --------------------------------------------------

browseButton.addEventListener("click", () => {

    fileInput.click();

});


uploadArea.addEventListener("click", (event) => {

    if (
        event.target.closest("button") ||
        event.target.closest("input")
    ) {
        return;
    }

    fileInput.click();

});


fileInput.addEventListener("change", () => {

    if (fileInput.files.length > 0) {

        selectFile(fileInput.files[0]);

    }

});


function selectFile(file) {

    hideMessage(uploadMessage);

    if (!file.name.toLowerCase().endsWith(".csv")) {

        showMessage(
            uploadMessage,
            "Please select a CSV file.",
            "error"
        );

        fileInput.value = "";
        return;

    }

    if (file.size > 10 * 1024 * 1024) {

        showMessage(
            uploadMessage,
            "File size must be below 10 MB.",
            "error"
        );

        fileInput.value = "";
        return;

    }

    selectedFile = file;

    fileName.textContent = file.name;
    fileSize.textContent = formatFileSize(file.size);

    fileInformation.classList.add("visible");

}


// --------------------------------------------------
// DRAG AND DROP
// --------------------------------------------------

uploadArea.addEventListener("dragover", (event) => {

    event.preventDefault();

    uploadArea.classList.add("dragover");

});


uploadArea.addEventListener("dragleave", () => {

    uploadArea.classList.remove("dragover");

});


uploadArea.addEventListener("drop", (event) => {

    event.preventDefault();

    uploadArea.classList.remove("dragover");

    const files = event.dataTransfer.files;

    if (files.length > 0) {

        selectFile(files[0]);

    }

});


// --------------------------------------------------
// UPLOAD DATASET
// --------------------------------------------------

uploadButton.addEventListener("click", async () => {

    if (!selectedFile) {

        showMessage(
            uploadMessage,
            "Please select a CSV file first.",
            "error"
        );

        return;

    }

    const formData = new FormData();

    formData.append("file", selectedFile);

    uploadButton.disabled = true;
    uploadButton.textContent = "Uploading...";

    showMessage(
        uploadMessage,
        "Uploading and processing your dataset...",
        "loading"
    );

    try {

        const response = await fetch("/api/upload", {

            method: "POST",
            body: formData

        });

        const data = await response.json();

        if (!response.ok) {

            throw new Error(
                data.detail || "Upload failed."
            );

        }

        showMessage(
            uploadMessage,
            `${data.message} ${data.rows} rows and ${data.columns} columns imported.`,
            "success"
        );

        selectedFile = null;
        fileInput.value = "";

        fileInformation.classList.remove("visible");

        await loadDatasetStatus();

    }

    catch (error) {

        showMessage(
            uploadMessage,
            error.message,
            "error"
        );

    }

    finally {

        uploadButton.disabled = false;
        uploadButton.innerHTML = 'Upload dataset <span>→</span>';

    }

});


// --------------------------------------------------
// LOAD DATASET STATUS
// --------------------------------------------------

async function loadDatasetStatus() {

    try {

        const response = await fetch("/api/status");

        const data = await response.json();

        const status = document.getElementById("dataset-status");
        const rows = document.getElementById("total-rows");
        const columns = document.getElementById("total-columns");
        const sidebarStatus = document.getElementById("sidebar-status");

        if (data.uploaded) {

            status.textContent = "Connected";
            rows.textContent = Number(data.rows).toLocaleString();
            columns.textContent = data.columns;

            sidebarStatus.textContent = "Dataset connected";

        } else {

            status.textContent = "Not uploaded";
            rows.textContent = "—";
            columns.textContent = "—";

            sidebarStatus.textContent = "Waiting for dataset";

        }

    }

    catch (error) {

        console.error("Status error:", error);

    }

}


// --------------------------------------------------
// QUESTION SUGGESTIONS
// --------------------------------------------------

document.querySelectorAll(".suggestion-chip").forEach(button => {

    button.addEventListener("click", () => {

        questionInput.value = button.dataset.question;

        questionInput.focus();

    });

});


// --------------------------------------------------
// ASK GEMINI
// --------------------------------------------------

askButton.addEventListener("click", askQuestion);


questionInput.addEventListener("keydown", (event) => {

    if (event.key === "Enter" && !event.shiftKey) {

        event.preventDefault();

        askQuestion();

    }

});


async function askQuestion() {

    const question = questionInput.value.trim();

    hideMessage(questionMessage);

    if (!question) {

        showMessage(
            questionMessage,
            "Please enter a question.",
            "error"
        );

        return;

    }

    askButton.disabled = true;
    askButton.textContent = "Analyzing...";

    resultsSection.classList.remove("visible");

    showMessage(
        questionMessage,
        "Gemini is generating your SQL query and analyzing the database...",
        "loading"
    );

    try {

        const response = await fetch("/api/ask", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                question: question
            })

        });

        const data = await response.json();

        if (!response.ok) {

            throw new Error(
                data.detail || "Unable to process your question."
            );

        }

        displayResults(data);

        showMessage(
            questionMessage,
            "Analysis completed successfully.",
            "success"
        );

    }

    catch (error) {

        showMessage(
            questionMessage,
            error.message,
            "error"
        );

    }

    finally {

        askButton.disabled = false;
        askButton.innerHTML = 'Generate analysis <span>→</span>';

    }

}


// --------------------------------------------------
// DISPLAY SQL AND RESULTS
// --------------------------------------------------

function displayResults(data) {

    sqlOutput.textContent = data.sql;

    resultCount.textContent =
        `${data.row_count} ${data.row_count === 1 ? "row" : "rows"}`;

    const thead = resultsTable.querySelector("thead");
    const tbody = resultsTable.querySelector("tbody");

    thead.replaceChildren();
    tbody.replaceChildren();

    // Table header

    const headerRow = document.createElement("tr");

    data.columns.forEach(column => {

        const th = document.createElement("th");

        th.textContent = column;

        headerRow.appendChild(th);

    });

    thead.appendChild(headerRow);


    // Table rows

    data.rows.forEach(row => {

        const tr = document.createElement("tr");

        data.columns.forEach(column => {

            const td = document.createElement("td");

            const value = row[column];

            td.textContent =
                value === null || value === undefined
                    ? "—"
                    : String(value);

            tr.appendChild(td);

        });

        tbody.appendChild(tr);

    });


    if (data.rows.length === 0) {

        const tr = document.createElement("tr");
        const td = document.createElement("td");

        td.colSpan = Math.max(data.columns.length, 1);
        td.textContent = "No records found.";

        tr.appendChild(td);
        tbody.appendChild(tr);

    }


    document.getElementById("truncated-note").textContent =
        data.truncated
            ? "Showing the first 200 results. Additional rows were omitted."
            : "";


    resultsSection.classList.add("visible");

    resultsSection.scrollIntoView({
        behavior: "smooth",
        block: "start"
    });

}


// --------------------------------------------------
// COPY GENERATED SQL
// --------------------------------------------------

document.getElementById("copy-sql").addEventListener("click", async () => {

    try {

        await navigator.clipboard.writeText(sqlOutput.textContent);

        const button = document.getElementById("copy-sql");

        button.textContent = "Copied!";

        setTimeout(() => {

            button.textContent = "Copy query";

        }, 1500);

    }

    catch (error) {

        alert("Unable to copy SQL query.");

    }

});


// --------------------------------------------------
// INITIALIZE APPLICATION
// --------------------------------------------------

document.addEventListener("DOMContentLoaded", () => {

    loadDatasetStatus();

});
