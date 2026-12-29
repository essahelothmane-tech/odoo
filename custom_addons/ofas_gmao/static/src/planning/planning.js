document.getElementById("print").addEventListener("click", () => window.print());
for (const button of document.querySelectorAll(".zone button")) {
    button.addEventListener("click", () => {
        const closed = button.closest("tbody").classList.toggle("closed");
        button.setAttribute("aria-expanded", String(!closed));
        button.querySelector(".arrow").textContent = closed ? "▸" : "▾";
    });
}
