Rails.application.routes.draw do
  get "/healthz", to: "reference#health"
  post "/v1/items", to: "reference#create"
  get "/v1/items/:id", to: "reference#show"
  post "/v1/items/:id/rebuild", to: "reference#rebuild"
end
