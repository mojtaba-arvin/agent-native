require_relative "boot"
require "rails"
require "action_controller/railtie"

module E012Rails
  class Application < Rails::Application
    config.load_defaults 8.1
    config.api_only = true
    config.autoload_paths << Rails.root.join("lib")
    config.eager_load_paths << Rails.root.join("lib")
    config.secret_key_base = ENV.fetch("SECRET_KEY_BASE", "e012-reference-only-not-for-production")
    config.eager_load = true
    config.logger = ActiveSupport::Logger.new($stdout)
  end
end
