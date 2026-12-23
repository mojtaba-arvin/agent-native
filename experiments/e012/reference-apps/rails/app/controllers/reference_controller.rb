require "json"

class ReferenceController < ActionController::API
  before_action :authenticate!, except: :health

  def health
    unless ReferenceContract.database_ready?
      render json: { error: "unavailable" }, status: :service_unavailable
      return
    end
    render json: { status: "ok" }
  rescue StandardError
    render json: { error: "unavailable" }, status: :service_unavailable
  end

  def create
    item_payload = ReferenceContract.validate_item_payload(JSON.parse(request.raw_post))
    item = ReferenceContract.create_item(
      @principal,
      request.headers["Idempotency-Key"],
      item_payload["title"],
      item_payload["description"]
    )
    render json: item, status: :created
  rescue JSON::ParserError, ArgumentError
    render json: { error: "invalid_request" }, status: :bad_request
  rescue ReferenceContract::Forbidden
    render json: { error: "forbidden" }, status: :forbidden
  rescue ReferenceContract::Conflict
    render json: { error: "idempotency_conflict" }, status: :conflict
  end

  def show
    item = ReferenceContract.get_item(@principal, params[:id])
    if item.nil?
      render json: { error: "not_found" }, status: :not_found
    else
      render json: item
    end
  end

  def rebuild
    job_id = ReferenceContract.enqueue_rebuild(
      @principal, params[:id], request.headers["Idempotency-Key"]
    )
    if job_id.nil?
      render json: { error: "not_found" }, status: :not_found
    else
      render json: { job_id: job_id, status: "queued" }, status: :accepted
    end
  rescue ArgumentError
    render json: { error: "invalid_request" }, status: :bad_request
  rescue ReferenceContract::Forbidden
    render json: { error: "forbidden" }, status: :forbidden
  rescue ReferenceContract::Conflict
    render json: { error: "idempotency_conflict" }, status: :conflict
  end

  private

  def authenticate!
    @principal = ReferenceContract.principal_from_authorization(request.headers["Authorization"])
    render json: { error: "unauthorized" }, status: :unauthorized if @principal.nil?
  end
end
