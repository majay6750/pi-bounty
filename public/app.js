const loginButton = document.querySelector("#login");
const payButton = document.querySelector("#pay");
const createBountyButton = document.querySelector("#create-bounty");
const statusNode = document.querySelector("#status");
const payStatusNode = document.querySelector("#pay-status");
const bountyStatusNode = document.querySelector("#bounty-status");
const guestCard = document.querySelector("#guest");
const accountCard = document.querySelector("#account");
const composerCard = document.querySelector("#bounty-composer");
const tasksListNode = document.querySelector("#tasks-list");
const devEarningsNode = document.querySelector("#dev-earnings");

let accessToken = null;
let currentUser = null;
let tasksCache = [];
let pendingBountyDraft = null;

Pi.init({ version: "2.0", sandbox: true });

function setStatus(node, message) {
  if (node) {
    node.textContent = message;
  }
}

async function postJson(path, body, authenticated) {
  const headers = { "Content-Type": "application/json" };
  if (authenticated && accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  const response = await fetch(path, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || "Request failed");
  }
  return payload;
}

async function verifySession(token) {
  const payload = await postJson("/api/session", { accessToken: token }, false);
  return payload.user;
}

function showAccount(user) {
  currentUser = user;
  document.querySelector("#username").textContent = user.username || "Pioneer";
  document.querySelector("#uid").textContent = user.uid;
  guestCard.classList.add("hidden");
  accountCard.classList.remove("hidden");
  composerCard.classList.remove("hidden");
  renderTasks();
}

async function publishBountyTask(draft) {
  setStatus(bountyStatusNode, "Payment complete! Publishing bounty to board...");
  await postJson("/api/tasks", draft, true);
  pendingBountyDraft = null;
  document.querySelector("#bounty-title").value = "";
  document.querySelector("#bounty-desc").value = "";
  setStatus(bountyStatusNode, "Bounty funded and published!");
  await loadTasks();
}

async function onIncompletePaymentFound(payment) {
  setStatus(payStatusNode, "An unfinished payment was found. Resolving it on the server.");
  try {
    const payload = await postJson(
      "/api/payments/incomplete",
      { paymentId: payment.identifier },
      false,
    );
    setStatus(payStatusNode, payload.message || "Unfinished payment updated");
  } catch (error) {
    setStatus(payStatusNode, error.message);
  }
}

async function signIn() {
  loginButton.disabled = true;
  setStatus(statusNode, "Waiting for Pi approval...");
  try {
    const auth = await Pi.authenticate(["username", "payments"], onIncompletePaymentFound);
    accessToken = auth.accessToken;
    const user = await verifySession(accessToken);
    showAccount(user);
    setStatus(payStatusNode, "Server verified this Pioneer with Pi /me.");
  } catch (error) {
    setStatus(statusNode, error && error.message ? error.message : "Pi sign-in was cancelled");
  } finally {
    loginButton.disabled = false;
  }
}

async function payForDemo() {
  if (!currentUser || !accessToken) return;
  payButton.disabled = true;
  setStatus(payStatusNode, "Loading the demo purchase...");
  try {
    const offer = await fetch("/api/catalog").then((r) => r.json());
    await Pi.createPayment(
      { amount: offer.amount, memo: offer.memo, metadata: offer.metadata },
      {
        onReadyForServerApproval: async (paymentId) => {
          setStatus(payStatusNode, "Approving payment on server...");
          await postJson("/api/payments/approve", { paymentId }, true);
        },
        onReadyForServerCompletion: async (paymentId, txid) => {
          setStatus(payStatusNode, "Completing transaction on server...");
          const res = await postJson("/api/payments/complete", { paymentId, txid }, true);
          setStatus(payStatusNode, res.message || "Payment completed on the server.");
        },
        onCancel: () => setStatus(payStatusNode, "Payment cancelled"),
        onError: (error) => {
          setStatus(payStatusNode, error && error.message ? error.message : "Payment failed");
        },
      },
    );
  } catch (error) {
    setStatus(payStatusNode, error && error.message ? error.message : "Could not start payment");
  } finally {
    payButton.disabled = false;
  }
}

function updateEarningsDisplay() {
  if (!currentUser) {
    devEarningsNode.textContent = "0 Pi";
    return;
  }
  const total = tasksCache
    .filter((t) => t.status === "paid" && t.dev_uid === currentUser.uid)
    .reduce((sum, t) => sum + (Number(t.amount_pi) || 0), 0);
  devEarningsNode.textContent = `${total} Pi`;
}

function createEl(tag, text, className) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function renderTasks() {
  tasksListNode.textContent = "";
  updateEarningsDisplay();

  if (!tasksCache.length) {
    tasksListNode.appendChild(createEl("p", "No dev bounties posted yet. Create the first one above!"));
    return;
  }

  tasksCache.forEach((task) => {
    const item = createEl("article", undefined, "bounty-item");
    const header = createEl("div", undefined, "bounty-header");
    header.appendChild(createEl("strong", `${task.title} (${task.amount_pi} Pi)`));
    header.appendChild(createEl("span", task.status.toUpperCase(), `badge badge-${task.status}`));
    item.appendChild(header);

    item.appendChild(createEl("p", task.description));
    item.appendChild(
      createEl("p", `Client: ${task.client_username || task.client_uid}`, "uid"),
    );

    if (task.dev_username) {
      item.appendChild(createEl("p", `Assigned Dev: ${task.dev_username}`, "uid"));
    }
    if (task.submission_url || task.submission_notes) {
      const subText = `Submission: ${task.submission_url || ""} ${task.submission_notes ? "— " + task.submission_notes : ""}`.trim();
      item.appendChild(createEl("p", subText, "uid"));
    }

    if (currentUser && accessToken) {
      const actions = createEl("div", undefined, "bounty-actions");

      if (task.status === "open" && task.client_uid !== currentUser.uid) {
        const claimBtn = createEl("button", "Claim Bounty");
        claimBtn.type = "button";
        claimBtn.addEventListener("click", async () => {
          claimBtn.disabled = true;
          try {
            await postJson("/api/tasks/claim", { taskId: task.id }, true);
            await loadTasks();
          } catch (err) {
            alert(err.message);
            claimBtn.disabled = false;
          }
        });
        actions.appendChild(claimBtn);
      } else if (task.status === "open" && task.client_uid === currentUser.uid) {
        actions.appendChild(createEl("span", "Posted by you — waiting for a developer to claim", "uid"));
      }

      if (task.status === "claimed" && task.dev_uid === currentUser.uid) {
        const urlInput = document.createElement("input");
        urlInput.type = "text";
        urlInput.placeholder = "GitHub PR / Demo URL";

        const notesInput = document.createElement("input");
        notesInput.type = "text";
        notesInput.placeholder = "Work summary notes";

        const submitBtn = createEl("button", "Submit Deliverable");
        submitBtn.type = "button";
        submitBtn.addEventListener("click", async () => {
          submitBtn.disabled = true;
          try {
            await postJson(
              "/api/tasks/submit",
              {
                taskId: task.id,
                submissionUrl: urlInput.value.trim(),
                submissionNotes: notesInput.value.trim(),
              },
              true,
            );
            await loadTasks();
          } catch (err) {
            alert(err.message);
            submitBtn.disabled = false;
          }
        });

        actions.appendChild(urlInput);
        actions.appendChild(notesInput);
        actions.appendChild(submitBtn);
      }

      if (task.status === "submitted" && task.client_uid === currentUser.uid) {
        const releaseBtn = createEl("button", "Approve & Release Bounty");
        releaseBtn.type = "button";
        releaseBtn.addEventListener("click", async () => {
          releaseBtn.disabled = true;
          try {
            await postJson("/api/tasks/release", { taskId: task.id }, true);
            await loadTasks();
          } catch (err) {
            alert(err.message);
            releaseBtn.disabled = false;
          }
        });
        actions.appendChild(releaseBtn);
      }

      if (actions.childNodes.length) {
        item.appendChild(actions);
      }
    }

    tasksListNode.appendChild(item);
  });
}

async function loadTasks() {
  try {
    const res = await fetch("/api/tasks");
    const data = await res.json();
    tasksCache = Array.isArray(data.tasks) ? data.tasks : [];
    renderTasks();
  } catch (_err) {
    tasksListNode.textContent = "Could not load bounties.";
  }
}

async function createBounty() {
  if (!currentUser || !accessToken) return;
  const titleInput = document.querySelector("#bounty-title");
  const descInput = document.querySelector("#bounty-desc");
  const amountInput = document.querySelector("#bounty-amount");

  const title = titleInput.value.trim();
  const description = descInput.value.trim();
  const amountPi = parseFloat(amountInput.value);

  if (title.length < 3) {
    setStatus(bountyStatusNode, "Please enter a task title (at least 3 characters).");
    return;
  }
  if (!description) {
    setStatus(bountyStatusNode, "Please enter task requirements.");
    return;
  }
  if (!(amountPi > 0)) {
    setStatus(bountyStatusNode, "Please enter a valid Pi bounty amount.");
    return;
  }

  createBountyButton.disabled = true;

  if (
    pendingBountyDraft &&
    pendingBountyDraft.paymentId &&
    pendingBountyDraft.title === title
  ) {
    try {
      await publishBountyTask(pendingBountyDraft);
    } catch (err) {
      setStatus(bountyStatusNode, err.message || "Could not publish bounty");
    } finally {
      createBountyButton.disabled = false;
    }
    return;
  }

  setStatus(bountyStatusNode, "Opening Pi Wallet to fund bounty...");

  Pi.createPayment(
    {
      amount: amountPi,
      memo: `Bounty: ${title.slice(0, 80)}`,
      metadata: { type: "dev_bounty", title },
    },
    {
      onReadyForServerApproval: async (paymentId) => {
        setStatus(bountyStatusNode, "Approving payment on server...");
        await postJson("/api/payments/approve", { paymentId }, true);
        setStatus(bountyStatusNode, "Approved! Confirm payment in Pi Wallet...");
      },
      onReadyForServerCompletion: async (paymentId, txid) => {
        setStatus(bountyStatusNode, "Completing transaction on server...");
        await postJson("/api/payments/complete", { paymentId, txid }, true);
        pendingBountyDraft = {
          title,
          description,
          amount_pi: amountPi,
          paymentId,
        };
        try {
          await publishBountyTask(pendingBountyDraft);
        } catch (err) {
          setStatus(
            bountyStatusNode,
            `Payment done (${paymentId}), click button again to publish: ${err.message}`,
          );
        } finally {
          createBountyButton.disabled = false;
        }
      },
      onCancel: () => {
        setStatus(bountyStatusNode, "Payment cancelled");
        createBountyButton.disabled = false;
      },
      onError: (error) => {
        setStatus(
          bountyStatusNode,
          error && error.message ? error.message : "Payment failed",
        );
        createBountyButton.disabled = false;
      },
    },
  ).catch((err) => {
    setStatus(bountyStatusNode, err && error.message ? err.message : "Could not start payment");
    createBountyButton.disabled = false;
  });
}

loginButton.addEventListener("click", signIn);
payButton.addEventListener("click", payForDemo);
createBountyButton.addEventListener("click", createBounty);

loadTasks();
