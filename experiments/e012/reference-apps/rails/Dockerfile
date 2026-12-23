ARG BASE_IMAGE
FROM --platform=linux/amd64 ${BASE_IMAGE}

ENV RAILS_ENV=production \
    BUNDLE_DEPLOYMENT=1 \
    BUNDLE_WITHOUT=development:test

WORKDIR /app
COPY rails/ /app/
COPY schema/ /app/schema/

RUN bundle config set deployment true \
    && bundle install --jobs 4 --retry 3

EXPOSE 8000
CMD ["bundle", "exec", "rails", "server", "-b", "0.0.0.0", "-p", "8000"]
