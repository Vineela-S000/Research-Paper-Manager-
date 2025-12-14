// Global JavaScript for Research Paper Manager

document.addEventListener('DOMContentLoaded', function() {
    // Initialize tooltips
    var tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'))
    var tooltipList = tooltipTriggerList.map(function (tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl)
    });

    // Add smooth scrolling to all links
    document.querySelectorAll('a[href^="#"]').forEach(anchor => {
        anchor.addEventListener('click', function (e) {
            e.preventDefault();
            document.querySelector(this.getAttribute('href')).scrollIntoView({
                behavior: 'smooth'
            });
        });
    });

    // Form validation enhancement
    const forms = document.querySelectorAll('.needs-validation');
    Array.from(forms).forEach(form => {
        form.addEventListener('submit', event => {
            if (!form.checkValidity()) {
                event.preventDefault();
                event.stopPropagation();
            }
            form.classList.add('was-validated');
        }, false);
    });

    // Auto-dismiss alerts after 5 seconds
    const alerts = document.querySelectorAll('.alert');
    alerts.forEach(alert => {
        setTimeout(() => {
            const bsAlert = new bootstrap.Alert(alert);
            bsAlert.close();
        }, 5000);
    });

    // File upload preview (for future enhancement)
    const fileInputs = document.querySelectorAll('input[type="file"]');
    fileInputs.forEach(input => {
        input.addEventListener('change', function() {
            const fileName = this.files[0]?.name;
            if (fileName) {
                const label = this.nextElementSibling || this.parentElement.nextElementSibling;
                if (label && label.classList.contains('form-label')) {
                    label.textContent = `Selected: ${fileName}`;
                }
            }
        });
    });

    // Dynamic progress bars animation
    const progressBars = document.querySelectorAll('.progress-bar');
    progressBars.forEach(bar => {
        const width = bar.style.width;
        bar.style.width = '0%';
        setTimeout(() => {
            bar.style.width = width;
            bar.style.transition = 'width 1s ease-in-out';
        }, 100);
    });

    // Card hover effects
    const cards = document.querySelectorAll('.card');
    cards.forEach(card => {
        card.addEventListener('mouseenter', function() {
            this.style.transform = 'translateY(-10px) scale(1.02)';
        });
        
        card.addEventListener('mouseleave', function() {
            this.style.transform = 'translateY(0) scale(1)';
        });
    });

    // Search functionality (for future enhancement)
    const searchInput = document.getElementById('searchInput');
    if (searchInput) {
        searchInput.addEventListener('input', function() {
            const searchTerm = this.value.toLowerCase();
            const items = document.querySelectorAll('.searchable-item');
            
            items.forEach(item => {
                const text = item.textContent.toLowerCase();
                if (text.includes(searchTerm)) {
                    item.style.display = '';
                } else {
                    item.style.display = 'none';
                }
            });
        });
    }

    // Dark mode toggle (for future enhancement)
    const darkModeToggle = document.getElementById('darkModeToggle');
    if (darkModeToggle) {
        darkModeToggle.addEventListener('click', function() {
            document.body.classList.toggle('dark-mode');
            localStorage.setItem('darkMode', document.body.classList.contains('dark-mode'));
        });

        // Check for saved dark mode preference
        if (localStorage.getItem('darkMode') === 'true') {
            document.body.classList.add('dark-mode');
        }
    }

    // Print functionality
    const printButtons = document.querySelectorAll('.print-btn');
    printButtons.forEach(btn => {
        btn.addEventListener('click', function() {
            window.print();
        });
    });

    // Copy to clipboard functionality
    const copyButtons = document.querySelectorAll('.copy-btn');
    copyButtons.forEach(btn => {
        btn.addEventListener('click', function() {
            const textToCopy = this.getAttribute('data-copy');
            navigator.clipboard.writeText(textToCopy).then(() => {
                // Show success message
                const originalText = this.innerHTML;
                this.innerHTML = '<i class="fas fa-check"></i> Copied!';
                setTimeout(() => {
                    this.innerHTML = originalText;
                }, 2000);
            });
        });
    });

    // Navbar live search (title lookup)
    const navSearchInput = document.getElementById('navSearchInput');
    const navSearchResults = document.getElementById('navSearchResults');
    if (navSearchInput && navSearchResults) {
        let debounceTimer = null;
        navSearchInput.addEventListener('input', function() {
            const q = this.value.trim();
            // hide when empty
            if (!q) {
                navSearchResults.style.display = 'none';
                navSearchResults.innerHTML = '';
                    // Position the results dropdown directly under the input and match its width
                    try {
                        // reset any inline right/top to allow left positioning
                        navSearchResults.style.right = 'auto';
                        const inputRect = navSearchInput.getBoundingClientRect();
                        // Calculate offset relative to the parent (the form which is position:relative)
                        const parentRect = navSearchInput.parentElement.getBoundingClientRect();
                        const left = navSearchInput.offsetLeft; // relative to parent
                        const top = navSearchInput.offsetTop + navSearchInput.offsetHeight; // relative to parent
                        navSearchResults.style.left = `${left}px`;
                        navSearchResults.style.top = `${top}px`;
                        navSearchResults.style.width = `${navSearchInput.offsetWidth}px`;
                    } catch (e) {
                        // ignore positioning errors
                        console.warn('Positioning nav search results failed', e);
                    }
                return;
            }

            if (debounceTimer) clearTimeout(debounceTimer);
            debounceTimer = setTimeout(async () => {
                try {
                    const resp = await fetch(`/api/search_paper?q=${encodeURIComponent(q)}`);
                    if (!resp.ok) throw new Error('Search request failed');
                    const data = await resp.json();
                    navSearchResults.innerHTML = '';
                    if (data && data.success && data.results && data.results.length > 0) {
                        data.results.forEach(r => {
                            const a = document.createElement('a');
                            a.href = `/paper/${r.id}`;
                            a.className = 'list-group-item list-group-item-action';
                            a.textContent = r.title || '(untitled)';
                            navSearchResults.appendChild(a);
                        });
                    } else {
                        const div = document.createElement('div');
                        div.className = 'list-group-item list-group-item-light';
                        div.textContent = 'Title not found';
                        navSearchResults.appendChild(div);
                    }
                    navSearchResults.style.display = 'block';
                    // If window resizes, hide results to avoid mis-positioning (user can re-trigger by typing)
                    const onResize = () => { navSearchResults.style.display = 'none'; window.removeEventListener('resize', onResize); };
                    window.addEventListener('resize', onResize);
                } catch (err) {
                    console.error('Search error', err);
                }
            }, 300);
        });

        // hide results when clicking outside
        document.addEventListener('click', function(e) {
            if (!navSearchResults.contains(e.target) && e.target !== navSearchInput) {
                navSearchResults.style.display = 'none';
            }
        });
    }
});

// Utility functions
function showLoading(message = 'Processing...') {
    // Create loading overlay
    const overlay = document.createElement('div');
    overlay.className = 'loading-overlay';
    overlay.innerHTML = `
        <div class="loading-spinner">
            <div class="spinner-border text-primary" role="status">
                <span class="visually-hidden">Loading...</span>
            </div>
            <p class="mt-2">${message}</p>
        </div>
    `;
    
    // Add styles if not already added
    if (!document.querySelector('#loading-styles')) {
        const styles = document.createElement('style');
        styles.id = 'loading-styles';
        styles.textContent = `
            .loading-overlay {
                position: fixed;
                top: 0;
                left: 0;
                width: 100%;
                height: 100%;
                background: rgba(0, 0, 0, 0.7);
                display: flex;
                justify-content: center;
                align-items: center;
                z-index: 9999;
                backdrop-filter: blur(5px);
            }
            .loading-spinner {
                background: white;
                padding: 2rem;
                border-radius: 15px;
                text-align: center;
                box-shadow: 0 10px 30px rgba(0, 0, 0, 0.3);
            }
        `;
        document.head.appendChild(styles);
    }
    
    document.body.appendChild(overlay);
    return overlay;
}

function hideLoading(overlay) {
    if (overlay && overlay.parentNode) {
        overlay.parentNode.removeChild(overlay);
    }
}

// API call wrapper
async function apiCall(url, options = {}) {
    const loading = showLoading();
    try {
        const response = await fetch(url, {
            headers: {
                'Content-Type': 'application/json',
                ...options.headers
            },
            ...options
        });
        
        const data = await response.json();
        hideLoading(loading);
        return data;
    } catch (error) {
        hideLoading(loading);
        console.error('API call failed:', error);
        throw error;
    }
}

// Export functions for use in other scripts
window.RPM = {
    showLoading,
    hideLoading,
    apiCall
};