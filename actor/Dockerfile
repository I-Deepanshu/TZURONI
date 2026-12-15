FROM apify/actor-node-puppeteer-chrome:20
COPY --chown=myuser:myuser package.json ./
RUN npm --quiet set progress=false \
 && npm install --omit=dev --omit=optional --no-audit --no-fund \
 && echo "Installed:" && (npm ls --omit=dev --all || true)
COPY --chown=myuser:myuser . ./
CMD ./start_xvfb_and_run_cmd.sh && npm start --silent
