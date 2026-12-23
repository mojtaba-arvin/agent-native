ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE} AS build

ENV RAILS_ENV=production \
    BUNDLE_DEPLOYMENT=1 \
    BUNDLE_PATH=/usr/local/bundle \
    BUNDLE_WITHOUT=development:test

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY rails/ /app/
COPY schema/ /app/schema/

RUN bundle config set deployment true \
    && bundle install --jobs 4 --retry 3

FROM --platform=linux/amd64 ${BASE_IMAGE} AS runtime

ENV RAILS_ENV=production \
    BUNDLE_DEPLOYMENT=1 \
    BUNDLE_PATH=/usr/local/bundle \
    BUNDLE_WITHOUT=development:test

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /usr/local/bundle /usr/local/bundle
COPY --from=build /app /app/

EXPOSE 8000
CMD ["bundle", "exec", "puma", "-b", "tcp://0.0.0.0:8000"]
