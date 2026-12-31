const dialog = document.querySelector('#image-preview');

if (dialog) {
    for (const control of document.querySelectorAll('[data-image-preview]')) {
        control.addEventListener('click', () => {
            const image = control.querySelector('img');
            if (!image) return;
            dialog.querySelector('img').src = image.currentSrc || image.src;
            dialog.querySelector('img').alt = image.alt;
            dialog.querySelector('h2').textContent = image.alt;
            dialog.showModal();
        });
    }
    dialog.addEventListener('click', (event) => {
        if (event.target === dialog) dialog.close();
    });
}

const languageLink = document.querySelector('[data-language-link]');
if (languageLink && window.location.hash) {
    languageLink.hash = window.location.hash;
}
window.addEventListener('hashchange', () => {
    if (languageLink) languageLink.hash = window.location.hash;
});

const slideshow = document.querySelector('[data-hero-slideshow]');
const slideshowControls = slideshow?.querySelector('[data-slideshow-controls]');
if (slideshowControls) {
    const slides = [...slideshow.querySelectorAll('[data-hero-slide]')];
    const count = slideshowControls.querySelector('[data-slide-count]');
    const toggle = slideshowControls.querySelector('[data-slide-play]');
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let current = 0;
    let timer;

    function advance(step) {
        slides[current].hidden = true;
        current = (current + step + slides.length) % slides.length;
        slides[current].hidden = false;
        count.textContent = `${current + 1} / ${slides.length}`;
    }

    function setPlaying(playing) {
        window.clearInterval(timer);
        timer = playing ? window.setInterval(() => {
            if (!document.hidden && !slideshow.matches(':hover')) advance(1);
        }, 6000) : undefined;
        toggle.textContent = playing ? toggle.dataset.pauseLabel : toggle.dataset.playLabel;
        count.setAttribute('aria-live', playing ? 'off' : 'polite');
    }

    for (const control of slideshowControls.querySelectorAll('[data-slide-step]')) {
        control.addEventListener('click', () => {
            setPlaying(false);
            advance(Number(control.dataset.slideStep));
        });
    }
    toggle.addEventListener('click', () => setPlaying(timer === undefined));
    reducedMotion.addEventListener('change', () => {
        if (reducedMotion.matches) setPlaying(false);
    });
    slideshowControls.hidden = false;
    setPlaying(!reducedMotion.matches);
}

const homeSections = document.querySelectorAll('[data-home-reveal]');
if (homeSections.length && 'IntersectionObserver' in window &&
    !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const reveal = new IntersectionObserver((entries, observer) => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            entry.target.classList.add('home-section-enter');
            observer.unobserve(entry.target);
        }
    }, { rootMargin: '0px 0px 36px 0px' });

    for (const section of homeSections) reveal.observe(section);
}
