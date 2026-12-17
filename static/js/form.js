(() => {
  const form = document.querySelector("#invoice-form");
  if (!form) return;

  const bodyStates = JSON.parse(document.body.dataset.states || "{}");
  const stateCodes = Object.fromEntries(Object.entries(bodyStates).map(([code, name]) => [name, code]));
  const submitButton = document.querySelector("#generate-button");
  const sellerState = document.querySelector("#seller-state");
  const buyerState = document.querySelector("#buyer-state");
  const placeOfSupply = document.querySelector("#place-of-supply");
  const gstinPattern = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;

  function messageElement(input) {
    let message = input.parentElement.querySelector(".client-gstin-error");
    if (!message) {
      message = document.createElement("p");
      message.className = "field-error client-gstin-error";
      input.parentElement.append(message);
    }
    return message;
  }

  function validateGstin(input, stateSelect, required) {
    const value = input.value.trim().toUpperCase();
    input.value = value;
    let error = "";
    if (!value && required) error = "GSTIN is required.";
    else if (value && !gstinPattern.test(value)) error = "Enter a valid 15-character GSTIN.";
    else if (value && stateSelect.value && stateCodes[stateSelect.value] !== value.slice(0, 2)) error = "GSTIN state code must match the selected state.";
    input.setCustomValidity(error);
    input.classList.toggle("invalid", Boolean(error));
    const message = messageElement(input);
    message.textContent = error;
  }

  function validateAll() {
    if (form.elements.seller_gstin && !form.elements.seller_gstin.readOnly) {
      validateGstin(form.elements.seller_gstin, sellerState, true);
    }
    validateGstin(form.elements.buyer_gstin, buyerState, false);
    if (sellerState.value) sellerState.classList.remove("invalid");
    if (buyerState.value) buyerState.classList.remove("invalid");
    if (placeOfSupply.value) placeOfSupply.classList.remove("invalid");
  }

  function syncPlaceOfSupply() {
    if (buyerState.value && (!placeOfSupply.value || placeOfSupply.dataset.manualOverride !== "true")) {
      placeOfSupply.value = buyerState.value;
      window.updateInvoiceTotals?.();
    }
  }

  function syncStateFromBuyerGstin() {
    const gstinInput = form.elements.buyer_gstin;
    if (!gstinInput) return;
    const raw = gstinInput.value.trim().toUpperCase();
    if (raw.length >= 2) {
      const derivedState = bodyStates[raw.slice(0, 2)];
      if (derivedState) {
        buyerState.value = derivedState;
        if (!placeOfSupply.value || placeOfSupply.dataset.manualOverride !== "true") {
          placeOfSupply.value = derivedState;
        }
        window.updateInvoiceTotals?.();
      }
    }
  }

  function removeLine(button) {
    const rows = document.querySelectorAll(".line-item");
    if (rows.length === 1) {
      const firstInput = rows[0].querySelector("input[name='description']");
      rows[0].querySelectorAll("input").forEach((input) => {
        if (input.name === "quantity") input.value = "1";
        else input.value = "";
      });
      rows[0].querySelector("select[name='gst_rate']").value = "18";
      firstInput.focus();
    } else {
      button.closest("tr").remove();
    }
    validateAll();
    window.updateInvoiceTotals?.();
  }

  document.querySelector("#add-line").addEventListener("click", () => {
    const fragment = document.querySelector("#line-template").content.cloneNode(true);
    document.querySelector("#line-items").append(fragment);
    const added = document.querySelector("#line-items tr:last-child input[name='description']");
    added.focus();
    validateAll();
    window.updateInvoiceTotals?.();
  });

  document.querySelector("#line-items").addEventListener("click", (event) => {
    const button = event.target.closest(".remove-line");
    if (button) removeLine(button);
  });

  placeOfSupply.addEventListener("change", () => {
    placeOfSupply.dataset.manualOverride = placeOfSupply.value ? "true" : "";
  });

  if (form.elements.buyer_gstin) {
    form.elements.buyer_gstin.addEventListener("input", () => {
      syncStateFromBuyerGstin();
      validateAll();
    });
  }

  const submitWrap = document.querySelector("#generate-button-wrap");
  if (submitWrap) {
    submitWrap.addEventListener("click", () => {
      if (!submitButton.disabled) return;
      const missingStates = [sellerState, buyerState, placeOfSupply].filter((el) => el && !el.value);
      missingStates.forEach((el) => el.classList.add("invalid"));
      if (missingStates.length > 0) {
        missingStates[0].focus();
      } else {
        form.reportValidity();
      }
    });
  }

  form.addEventListener("input", validateAll);
  form.addEventListener("change", (event) => {
    if (event.target === buyerState) syncPlaceOfSupply();
    validateAll();
    window.updateInvoiceTotals?.();
  });
  form.addEventListener("submit", (event) => {
    validateAll();
    if (!form.checkValidity()) {
      event.preventDefault();
      const missingStates = [sellerState, buyerState, placeOfSupply].filter((el) => el && !el.value);
      missingStates.forEach((el) => el.classList.add("invalid"));
      if (missingStates.length > 0) {
        missingStates[0].focus();
      } else {
        form.reportValidity();
      }
    }
  });

  syncPlaceOfSupply();
  validateAll();
  window.updateInvoiceTotals?.();
})();
