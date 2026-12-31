module.exports = {
    content: ['./templates/**/*.html', './cms/content.py'],
    theme: {
        extend: {
            colors: {
                royal: '#0047AB',
                'royal-dark': '#003380',
                accent: '#FF4500',
                gold: '#FFC107',
                lightbg: '#F8F9FA',
            },
            fontFamily: {
                sans: ['Poppins', 'Noto Sans Tamil', 'sans-serif'],
                tamil: ['Noto Sans Tamil', 'Poppins', 'sans-serif'],
            },
        },
    },
};
