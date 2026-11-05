// Fixed-size card: if the content runs into the bottom padding, drop stories from the last one until it fits.
(() => {
  const card = document.querySelector(".card");
  const limit = card.getBoundingClientRect().bottom - parseFloat(getComputedStyle(card).paddingBottom) + 1;
  const over = () => [...card.children].some(el => el.getBoundingClientRect().bottom > limit);
  const stories = [...card.querySelectorAll(".cstory")];
  while (over() && stories.length > 1) stories.pop().remove();
})();
